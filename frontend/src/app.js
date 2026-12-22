/**
 * Family Vacation Planner — Interactive Frontend Application (`frontend/src/app.js`)
 *
 * Implements:
 * - Rolling 1-Year Holiday Selection (`HOLIDAY_DIRECT_INTENT`) with upcoming year & holiday length `(N days)`
 *   initializing editable `#input-max-nights`
 * - Manual Date Entry + `±` Day Flexibility (`SPECIFIC_DATES`, optional `child.framework_type`)
 * - Exclusive El Al (`EL_AL_ONLY`) & single household Matmid balance (`#prof-matmid-points`)
 * - Default `ANYWHERE` destination discovery across all open El Al routes
 * - Boarding-Pass styled vacation proposal cards with visual flight route telemetry
 * - All 8 Israeli Ministry of Education (`MoEFrameworkType`) frameworks + age-based auto-suggestion
 * - BiDi Hebrew (`rtl` / `he`) & English (`ltr` / `en`) live layout switcher
 */

(function () {
  'use strict';

  const MOE_FRAMEWORKS = [
    { value: '', labelHe: 'ללא מסגרת / אופציונלי (Optional / null)', labelEn: 'Optional / None (Manual Dates)' },
    { value: 'DAYCARE_SUPERVISED', labelHe: 'מעונות יום בפיקוח (גילאי 0–3 — עד 8 באוגוסט)', labelEn: 'Supervised Daycare (Ages 0–3)' },
    { value: 'MUNICIPAL_GAN', labelHe: 'גני ילדים עירוניים (גילאי 3–6 — עד 30 ביוני + ניצנים)', labelEn: 'Municipal Kindergarten (Ages 3–6 + Nitzanim)' },
    { value: 'ELEMENTARY_1_3', labelHe: 'יסודי כיתות א׳–ג׳ (גילאי 6–9 — עד 30 ביוני + ניצנים)', labelEn: 'Elementary Grades 1–3 (+ Nitzanim)' },
    { value: 'ELEMENTARY_4_6', labelHe: 'יסודי כיתות ד׳–ו׳ (גילאי 9–12 — עד 30 ביוני)', labelEn: 'Elementary Grades 4–6' },
    { value: 'MIDDLE_SCHOOL_7_9', labelHe: 'חטיבת ביניים כיתות ז׳–ט׳ (גילאי 12–15 — עד 20 ביוני)', labelEn: 'Middle School Grades 7–9 (Ends June 20)' },
    { value: 'HIGH_SCHOOL_10_12', labelHe: 'תיכון כיתות י׳–י"ב (גילאי 15–18 — עד 20 ביוני + בגרויות)', labelEn: 'High School Grades 10–12 (Ends June 20)' },
    { value: 'SPECIAL_ED', labelHe: 'חינוך מיוחד (הארכה עד 15 באוגוסט)', labelEn: 'Special Education (Until Aug 15)' },
    { value: 'RELIGIOUS_HAREDI', labelHe: 'חינוך ממלכתי-דתי / חרדי', labelEn: 'Religious / Haredi Framework' }
  ];

  const CANONICAL_ROLLING_HOLIDAYS = [
    { code: 'ROSH_HASHANAH', nameHe: 'ראש השנה', nameEn: 'Rosh Hashanah' },
    { code: 'YOM_KIPPUR_SUKKOT_BRIDGE', nameHe: 'גשר יום כיפור–סוכות', nameEn: 'Yom Kippur–Sukkot Bridge' },
    { code: 'SUKKOT', nameHe: 'חופשת סוכות', nameEn: 'Sukkot Break' },
    { code: 'HANUKKAH', nameHe: 'חופשת חנוכה', nameEn: 'Hanukkah Break' },
    { code: 'PURIM', nameHe: 'חופשת פורים', nameEn: 'Purim Break' },
    { code: 'PESACH', nameHe: 'חופשת פסח', nameEn: 'Passover Break' },
    { code: 'YOM_HAATZMAUT', nameHe: 'יום העצמאות', nameEn: 'Independence Day' },
    { code: 'SHAVUOT', nameHe: 'חופשת שבועות', nameEn: 'Shavuot Break' },
    { code: 'SUMMER_JUNE_20_30', nameHe: 'החופש הגדול — 20–30 ביוני', nameEn: 'Summer Break — June 20–30' },
    { code: 'SUMMER_JULY', nameHe: 'החופש הגדול — יולי', nameEn: 'Summer Break — July' },
    { code: 'SUMMER_AUGUST', nameHe: 'החופש הגדול — אוגוסט', nameEn: 'Summer Break — August' }
  ];

  const CANONICAL_WORKPLACE_ROLLING_HOLIDAYS = [
    { code: 'ROSH_HASHANAH', nameHe: 'ראש השנה', nameEn: 'Rosh Hashanah', autumn: true },
    { code: 'YOM_KIPPUR_SUKKOT_BRIDGE', nameHe: 'גשר כיפור–סוכות', nameEn: 'Yom Kippur–Sukkot Bridge', autumn: true },
    { code: 'SUKKOT', nameHe: 'סוכות וחול המועד', nameEn: 'Sukkot & Chol HaMoed', autumn: true },
    { code: 'PESACH', nameHe: 'פסח וחול המועד', nameEn: 'Passover & Chol HaMoed', autumn: false },
    { code: 'YOM_HAATZMAUT', nameHe: 'יום העצמאות (גשר סופ״ש)', nameEn: 'Independence Day Bridge', autumn: false },
    { code: 'SHAVUOT', nameHe: 'חג השבועות (סופ״ש ארוך)', nameEn: 'Shavuot Long Weekend', autumn: false }
  ];

  const WORKPLACE_INDIVIDUAL_HOLIDAYS_CLIENT = [
    { code: 'ROSH_HASHANAH', nameHe: 'ראש השנה', nameEn: 'Rosh Hashanah', autumn: true },
    { code: 'SUKKOT', nameHe: 'סוכות בלבד (חול המועד)', nameEn: 'Sukkot Alone (Chol HaMoed)', autumn: true },
    { code: 'PESACH', nameHe: 'פסח וחול המועד', nameEn: 'Passover & Chol HaMoed', autumn: false },
    { code: 'YOM_HAATZMAUT', nameHe: 'יום העצמאות', nameEn: 'Independence Day', autumn: false },
    { code: 'SHAVUOT', nameHe: 'חג השבועות', nameEn: 'Shavuot', autumn: false }
  ];

  const WORKPLACE_MEGA_BRIDGE_HOLIDAYS_CLIENT = [
    {
      code: 'FULL_TISHREI',
      nameHe: 'כל חגי תשרי: ראש השנה → סוכות',
      nameEn: 'All Tishrei Holidays: Rosh Hashanah → Sukkot',
      constituents: ['ROSH_HASHANAH', 'YOM_KIPPUR', 'SUKKOT'],
      prio: 1
    },
    {
      code: 'YOM_KIPPUR_SUKKOT_BRIDGE',
      nameHe: 'גשר כיפור–סוכות',
      nameEn: 'Yom Kippur–Sukkot Bridge',
      constituents: ['YOM_KIPPUR', 'SUKKOT'],
      prio: 2
    },
    {
      code: 'ROSH_HASHANAH_KIPPUR_BRIDGE',
      nameHe: 'גשר ראש השנה–כיפור',
      nameEn: 'Rosh Hashanah–Yom Kippur Bridge',
      constituents: ['ROSH_HASHANAH', 'YOM_KIPPUR'],
      prio: 3
    }
  ];

  const WORKPLACE_RECOMMENDED_NIGHTS_CLIENT = {
    BEST_YEAR_MAXIMIZER: [3, 15],
    WEEKEND_GETAWAY: [2, 4],
    FULL_TISHREI: [16, 23],
    YOM_KIPPUR_SUKKOT_BRIDGE: [10, 16],
    YOM_KIPPUR_SUKKOT: [10, 16],
    ROSH_HASHANAH_KIPPUR_BRIDGE: [9, 13],
    SUKKOT: [4, 8],
    PESACH: [4, 7],
    ROSH_HASHANAH: [2, 4],
    YOM_HAATZMAUT: [2, 4],
    SHAVUOT: [2, 4]
  };

  const MAX_FLEXIBLE_RANGE_DAYS = 185;
  const FLEX_DURATION_PRESETS = {
    SHORT: [2, 4],
    WEEK: [6, 8],
    TWO_WEEKS: [12, 16]
  };
  const WEEKEND_FLEX_NIGHTS_MAP = {
    0: [2, 2],
    1: [2, 4],
    2: [2, 5]
  };
  const SMART_SEARCH_PRESETS = [
    {
      id: 'BEST_YEAR_MAXIMIZER',
      labelHe: '✨ הכי משתלמת',
      labelEn: '✨ Best value',
      minNights: 3,
      maxNights: 15
    },
    {
      id: 'WEEKEND_GETAWAY',
      labelHe: '🗓️ סופ״שים',
      labelEn: '🗓️ Weekends',
      minNights: 2,
      maxNights: 4
    },
    {
      id: 'HOLIDAY_PICKER',
      labelHe: '🎉 חגים וגשרים',
      labelEn: '🎉 Holidays & bridges',
      minNights: 4,
      maxNights: 7
    }
  ];
  const AIRPORT_TO_UI_METRO = {
    FCO: 'ROM',
    LHR: 'LON',
    LTN: 'LON',
    CDG: 'PAR',
    JFK: 'NYC',
    EWR: 'NYC',
    NRT: 'TYO',
    KIV: 'RMO'
  };

  function normalizeDestCodeForUiSelect(rawCode) {
    const clean = String(rawCode || '').trim().toUpperCase();
    if (!clean || clean === 'ANYWHERE' || clean === 'ALL') return 'ANYWHERE';
    const sel = typeof document !== 'undefined' ? document.getElementById('select-destination') : null;
    if (sel && sel.options) {
      const hasDirect = Array.from(sel.options).some(
        (o) => String(o.value || '').trim().toUpperCase() === clean
      );
      if (hasDirect) return clean;
    }
    if (AIRPORT_TO_UI_METRO[clean]) return AIRPORT_TO_UI_METRO[clean];
    return clean;
  }

  const SHORT_MONTHS_HE = [
    'ינו׳', 'פבר׳', 'מרץ', 'אפר׳', 'מאי', 'יונ׳',
    'יול׳', 'אוג׳', 'ספט׳', 'אוק׳', 'נוב׳', 'דצמ׳'
  ];
  const SHORT_MONTHS_HE_WITH_BET = [
    'בינו׳', 'בפבר׳', 'במרץ', 'באפר׳', 'במאי', 'ביונ׳',
    'ביול׳', 'באוג׳', 'בספט׳', 'באוק׳', 'בנוב׳', 'בדצמ׳'
  ];
  const SHORT_MONTHS_EN = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'
  ];
  const CARD_AIRPORT_TO_METRO = {
    FCO: 'ROM',
    CIA: 'ROM',
    LHR: 'LON',
    LTN: 'LON',
    LGW: 'LON',
    CDG: 'PAR',
    ORY: 'PAR',
    JFK: 'NYC',
    EWR: 'NYC',
    NRT: 'TYO',
    HND: 'TYO',
    MXP: 'MIL',
    LIN: 'MIL',
    BGY: 'MIL',
    RMO: 'KIV',
    KIV: 'RMO'
  };

  const AIRPORT_DISPLAY_LABELS_HE = {
    LHR: "לונדון הית'רו",
    LTN: 'לונדון לוטון',
    LGW: 'לונדון גטוויק',
    JFK: 'ניו יורק קנדי',
    EWR: 'ניו יורק ניוארק',
    CDG: 'פריז שארל דה גול',
    ORY: 'פריז אורלי',
    FCO: "רומא פיומיצ'ינו",
    CIA: "רומא צ'אמפינו",
    MXP: 'מילאנו מלפנסה',
    LIN: 'מילאנו לינטה',
    BGY: 'מילאנו ברגמו',
    NRT: 'טוקיו נריטה',
    HND: 'טוקיו הנדה'
  };

  const AIRPORT_DISPLAY_LABELS_EN = {
    LHR: 'London Heathrow',
    LTN: 'London Luton',
    LGW: 'London Gatwick',
    JFK: 'New York Kennedy',
    EWR: 'New York Newark',
    CDG: 'Paris Charles de Gaulle',
    ORY: 'Paris Orly',
    FCO: 'Rome Fiumicino',
    CIA: 'Rome Ciampino',
    MXP: 'Milan Malpensa',
    LIN: 'Milan Linate',
    BGY: 'Milan Bergamo',
    NRT: 'Tokyo Narita',
    HND: 'Tokyo Haneda'
  };

  const ALL_8_FRAMEWORKS = [
    'DAYCARE_SUPERVISED',
    'MUNICIPAL_GAN',
    'ELEMENTARY_1_3',
    'ELEMENTARY_4_6',
    'MIDDLE_SCHOOL_7_9',
    'HIGH_SCHOOL_10_12',
    'SPECIAL_ED',
    'RELIGIOUS_HAREDI'
  ];
  const K12_NO_DAYCARE = ALL_8_FRAMEWORKS.filter((fw) => fw !== 'DAYCARE_SUPERVISED');

  const BUNDLED_SCHOOL_YEAR_PERIODS = {
    '2025-2026': [
      { code: 'ROSH_HASHANAH', start: '2025-09-22', end: '2025-09-24', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'YOM_KIPPUR_SUKKOT', start: '2025-10-01', end: '2025-10-14', fws: ALL_8_FRAMEWORKS, overrides: { HIGH_SCHOOL_10_12: ['2025-10-01', '2025-10-15'] } },
      { code: 'HANUKKAH', start: '2025-12-16', end: '2025-12-22', fws: K12_NO_DAYCARE, overrides: {} },
      { code: 'PURIM', start: '2026-03-03', end: '2026-03-04', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'PESACH', start: '2026-03-24', end: '2026-04-08', fws: ALL_8_FRAMEWORKS, overrides: { DAYCARE_SUPERVISED: ['2026-04-01', '2026-04-08'] } },
      { code: 'YOM_HAATZMAUT', start: '2026-04-22', end: '2026-04-22', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'SHAVUOT', start: '2026-05-21', end: '2026-05-22', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'SUMMER_JUNE_20_30', start: '2026-06-19', end: '2026-06-30', fws: ['MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12'], overrides: {} },
      { code: 'SUMMER_JULY', start: '2026-07-01', end: '2026-07-31', fws: ['MUNICIPAL_GAN', 'ELEMENTARY_1_3', 'ELEMENTARY_4_6', 'MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12', 'RELIGIOUS_HAREDI'], overrides: {} },
      { code: 'SUMMER_AUGUST', start: '2026-08-01', end: '2026-08-31', fws: ALL_8_FRAMEWORKS, overrides: { DAYCARE_SUPERVISED: ['2026-08-09', '2026-08-31'], SPECIAL_ED: ['2026-08-16', '2026-08-31'] } }
    ],
    '2026-2027': [
      { code: 'ROSH_HASHANAH', start: '2026-09-11', end: '2026-09-13', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'YOM_KIPPUR_SUKKOT', start: '2026-09-20', end: '2026-10-03', fws: ALL_8_FRAMEWORKS, overrides: { HIGH_SCHOOL_10_12: ['2026-09-20', '2026-10-04'] } },
      { code: 'HANUKKAH', start: '2026-12-06', end: '2026-12-12', fws: K12_NO_DAYCARE, overrides: {} },
      { code: 'PURIM', start: '2027-03-23', end: '2027-03-24', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'PESACH', start: '2027-04-13', end: '2027-04-28', fws: ALL_8_FRAMEWORKS, overrides: { DAYCARE_SUPERVISED: ['2027-04-21', '2027-04-28'] } },
      { code: 'YOM_HAATZMAUT', start: '2027-05-12', end: '2027-05-12', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'SHAVUOT', start: '2027-06-10', end: '2027-06-11', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'SUMMER_JUNE_20_30', start: '2027-06-21', end: '2027-06-30', fws: ['MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12'], overrides: {} },
      { code: 'SUMMER_JULY', start: '2027-07-01', end: '2027-07-31', fws: ['MUNICIPAL_GAN', 'ELEMENTARY_1_3', 'ELEMENTARY_4_6', 'MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12', 'RELIGIOUS_HAREDI'], overrides: {} },
      { code: 'SUMMER_AUGUST', start: '2027-08-01', end: '2027-08-31', fws: ALL_8_FRAMEWORKS, overrides: { DAYCARE_SUPERVISED: ['2027-08-09', '2027-08-31'], SPECIAL_ED: ['2027-08-16', '2027-08-31'] } }
    ],
    '2027-2028': [
      { code: 'ROSH_HASHANAH', start: '2027-10-01', end: '2027-10-03', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'YOM_KIPPUR_SUKKOT', start: '2027-10-10', end: '2027-10-23', fws: ALL_8_FRAMEWORKS, overrides: { HIGH_SCHOOL_10_12: ['2027-10-10', '2027-10-24'] } },
      { code: 'HANUKKAH', start: '2027-12-26', end: '2028-01-01', fws: K12_NO_DAYCARE, overrides: {} },
      { code: 'PURIM', start: '2028-03-12', end: '2028-03-13', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'PESACH', start: '2028-04-02', end: '2028-04-17', fws: ALL_8_FRAMEWORKS, overrides: { DAYCARE_SUPERVISED: ['2028-04-10', '2028-04-17'] } },
      { code: 'YOM_HAATZMAUT', start: '2028-05-02', end: '2028-05-02', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'SHAVUOT', start: '2028-05-31', end: '2028-06-01', fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'SUMMER_JUNE_20_30', start: '2028-06-21', end: '2028-06-30', fws: ['MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12'], overrides: {} },
      { code: 'SUMMER_JULY', start: '2028-07-01', end: '2028-07-31', fws: ['MUNICIPAL_GAN', 'ELEMENTARY_1_3', 'ELEMENTARY_4_6', 'MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12', 'RELIGIOUS_HAREDI'], overrides: {} },
      { code: 'SUMMER_AUGUST', start: '2028-08-01', end: '2028-08-31', fws: ALL_8_FRAMEWORKS, overrides: { DAYCARE_SUPERVISED: ['2028-08-09', '2028-08-31'], SPECIAL_ED: ['2028-08-16', '2028-08-31'] } }
    ]
  };

  const DESTINATION_ICONS = {
    ROM: '🏛️',
    FCO: '🏛️',
    MXP: '🏔️',
    VCE: '🛶',
    VRN: '🎢',
    NAP: '🍕',
    ATH: '🏖️',
    RHO: '🏝️',
    HER: '🏝️',
    SKG: '🌊',
    CFU: '🏝️',
    EFL: '🏖️',
    PVK: '🏖️',
    JMK: '🏝️',
    JTR: '🌅',
    LCA: '☀️',
    PFO: '🏖️',
    TBS: '🏔️',
    BUS: '🌊',
    TIV: '⛵',
    TIA: '🏖️',
    DBV: '🏰',
    ZAG: '🏞️',
    LJU: '🏞️',
    BEG: '🏰',
    OTP: '🏰',
    SOF: '⛰️',
    RMO: '🍇',
    PAR: '🥐',
    CDG: '🥐',
    LYS: '⛷️',
    NCE: '🏖️',
    LON: '🎡',
    LHR: '🎡',
    LTN: '🎡',
    MAD: '💃',
    BCN: '🌊',
    GVA: '⛷️',
    ZRH: '🏔️',
    BSL: '🎢',
    MUC: '🏰',
    FRA: '🎢',
    VIE: '🎻',
    SZG: '⛷️',
    PRG: '🏰',
    BUD: '♨️',
    WAW: '🏰',
    KRK: '🎢',
    AMS: '🌷',
    BER: '🐻',
    LIS: '🚋',
    OPO: '🍷',
    DXB: '☀️',
    SEZ: '🏝️',
    NYC: '🗽',
    JFK: '🗽',
    EWR: '🗽',
    BOS: '🍂',
    MIA: '🌴',
    FLL: '🌴',
    LAX: '🎬',
    BKK: '🌴',
    HKT: '🏝️',
    TYO: '⛩️',
    NRT: '⛩️',
    EZE: '💃',
    CAG: '🏖️',
    CPH: '🚲',
    LAS: '🎰',
    RAK: '🕌',
    MRS: '⛵',
    DME: '🏛️',
    SFO: '🌉',
    ICN: '🏯',
    VAR: '🏖️'
  };

  const VACATION_TYPE_LABELS_HE = {
    ANY: '🌍 הכל (ללא סינון)',
    BEACH_AND_POOL: '🏖️ בטן-גב (חוף ובריכה)',
    NATURE_TRIP: '🥾 טיול בטבע ונופים',
    URBAN_CULTURE: '🏛️ עיר, תרבות ושופינג',
    FAMILY_ATTRACTIONS_PARKS: '🎢 פארקים ואטרקציות',
    SNOW_AND_SKI: '⛷️ חופשת שלג וסקי',
    WINTER_FESTIVE: '🎄 שווקי חורף'
  };

  const VACATION_TYPE_LABELS_EN = {
    ANY: '🌍 All Styles',
    BEACH_AND_POOL: '🏖️ Beach & Pool',
    NATURE_TRIP: '🥾 Nature & Hiking',
    URBAN_CULTURE: '🏛️ Urban & Culture',
    FAMILY_ATTRACTIONS_PARKS: '🎢 Theme Parks',
    SNOW_AND_SKI: '⛷️ Snow & Ski',
    WINTER_FESTIVE: '🎄 Winter Markets'
  };

  const INITIAL_PROPOSALS_LIMIT = 6;

  function escapeHtml(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function parseIsoParts(isoStr) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(isoStr || '').trim());
    if (!m) return null;
    return { y: Number(m[1]), m: Number(m[2]), d: Number(m[3]) };
  }

  function formatUtcDateIso(utcMs) {
    const dt = new Date(utcMs);
    const y = dt.getUTCFullYear();
    const m = String(dt.getUTCMonth() + 1).padStart(2, '0');
    const d = String(dt.getUTCDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }

  function isoToUtcMs(isoStr) {
    const p = parseIsoParts(isoStr);
    if (!p) return NaN;
    return Date.UTC(p.y, p.m - 1, p.d);
  }

  function addDaysIso(isoStr, deltaDays) {
    const ms = isoToUtcMs(isoStr);
    if (!Number.isFinite(ms)) return isoStr;
    return formatUtcDateIso(ms + Number(deltaDays) * 86400000);
  }

  function diffDaysIso(startIso, endIso) {
    const s = isoToUtcMs(startIso);
    const e = isoToUtcMs(endIso);
    if (!Number.isFinite(s) || !Number.isFinite(e)) return 0;
    return Math.round((e - s) / 86400000);
  }

  function utcWeekdayMon0(isoStr) {
    // Convert JS UTC day (Sun=0..Sat=6) to Python weekday (Mon=0..Fri=4, Sat=5, Sun=6)
    const jsDay = new Date(isoToUtcMs(isoStr)).getUTCDay();
    return (jsDay + 6) % 7;
  }

  function getAsOfOverrideIso() {
    if (typeof window !== 'undefined' && window.__FVP_REFERENCE_DATE__) {
      const cand = String(window.__FVP_REFERENCE_DATE__).trim().slice(0, 10);
      if (/^\d{4}-\d{2}-\d{2}$/.test(cand)) return cand;
    }
    try {
      const params = new URLSearchParams((typeof window !== 'undefined' && window.location && window.location.search) || '');
      const qAsOf = (params.get('as_of') || '').trim().slice(0, 10);
      if (/^\d{4}-\d{2}-\d{2}$/.test(qAsOf)) return qAsOf;
    } catch (_ignore) {
      // Ignore malformed query string
    }
    return null;
  }

  function getReferenceToday() {
    const overrideIso = getAsOfOverrideIso();
    if (overrideIso) return overrideIso;
    const now = new Date();
    const y = now.getFullYear();
    const m = String(now.getMonth() + 1).padStart(2, '0');
    const d = String(now.getDate()).padStart(2, '0');
    return `${y}-${m}-${d}`;
  }

  function inferSchoolYearForIso(isoStr) {
    const p = parseIsoParts(isoStr) || { y: 2026, m: 11, d: 19 };
    return p.m >= 9 ? `${p.y}-${p.y + 1}` : `${p.y - 1}-${p.y}`;
  }

  function isHebrewLeapYear(hebYear) {
    return (((7 * hebYear + 1) % 19) + 19) % 19 < 7;
  }

  function hebrewCalendarElapsedDays(hebYear) {
    const yPrev = hebYear - 1;
    const monthsElapsed =
      235 * Math.floor(yPrev / 19) +
      12 * (yPrev % 19) +
      Math.floor((7 * (yPrev % 19) + 1) / 19);
    const partsElapsed = 204 + 793 * (monthsElapsed % 1080);
    const hoursElapsed =
      5 +
      12 * monthsElapsed +
      793 * Math.floor(monthsElapsed / 1080) +
      Math.floor(partsElapsed / 1080);
    const conjunctionDay = 1 + 29 * monthsElapsed + Math.floor(hoursElapsed / 24);
    const conjunctionParts = 1080 * (hoursElapsed % 24) + (partsElapsed % 1080);

    let altDay = conjunctionDay;
    if (
      conjunctionParts >= 19440 ||
      (conjunctionDay % 7 === 2 && conjunctionParts >= 9924 && !isHebrewLeapYear(hebYear)) ||
      (conjunctionDay % 7 === 1 && conjunctionParts >= 16789 && isHebrewLeapYear(hebYear - 1))
    ) {
      altDay = conjunctionDay + 1;
    }
    const rem = altDay % 7;
    if (rem === 0 || rem === 3 || rem === 5) {
      return altDay + 1;
    }
    return altDay;
  }

  function roshHashanahIso(hebYear) {
    const anchorElapsed = hebrewCalendarElapsedDays(5786);
    const targetElapsed = hebrewCalendarElapsedDays(hebYear);
    return addDaysIso('2025-09-23', targetElapsed - anchorElapsed);
  }

  const WORKPLACE_YEAR_CACHE = {};

  function getWorkplaceHolidaySetsClient(hebYear) {
    if (WORKPLACE_YEAR_CACHE[hebYear]) {
      return WORKPLACE_YEAR_CACHE[hebYear];
    }
    const rh1 = roshHashanahIso(hebYear);
    const pes1 = addDaysIso(roshHashanahIso(hebYear + 1), -163);
    const fifthIyar = addDaysIso(pes1, 20);
    const wdIyar = utcWeekdayMon0(fifthIyar);
    let atzmautIso = fifthIyar;
    if (wdIyar === 4) atzmautIso = addDaysIso(fifthIyar, -1);
    else if (wdIyar === 5) atzmautIso = addDaysIso(fifthIyar, -2);
    else if (wdIyar === 0) atzmautIso = addDaysIso(fifthIyar, 1);
    const shavuotIso = addDaysIso(pes1, 50);

    const officialSet = new Set([
      rh1,
      addDaysIso(rh1, 1),
      addDaysIso(rh1, 9),
      addDaysIso(rh1, 14),
      addDaysIso(rh1, 21),
      pes1,
      addDaysIso(pes1, 6),
      atzmautIso,
      shavuotIso
    ]);
    const cholSet = new Set([
      addDaysIso(rh1, 15),
      addDaysIso(rh1, 16),
      addDaysIso(rh1, 17),
      addDaysIso(rh1, 18),
      addDaysIso(rh1, 19),
      addDaysIso(rh1, 20),
      addDaysIso(pes1, 1),
      addDaysIso(pes1, 2),
      addDaysIso(pes1, 3),
      addDaysIso(pes1, 4),
      addDaysIso(pes1, 5)
    ]);
    const entry = { rh1, pes1, atzmautIso, shavuotIso, officialSet, cholSet };
    WORKPLACE_YEAR_CACHE[hebYear] = entry;
    return entry;
  }

  function classifyWorkdayClient(isoDateStr) {
    const wd = utcWeekdayMon0(isoDateStr);
    if (wd === 4 || wd === 5) {
      return 'WEEKEND';
    }
    const gYear = Number(String(isoDateStr).slice(0, 4));
    const s = getWorkplaceHolidaySetsClient(gYear + 3760);
    const a = getWorkplaceHolidaySetsClient(gYear + 3761);
    if (s.officialSet.has(isoDateStr) || a.officialSet.has(isoDateStr)) {
      return 'OFFICIAL_HOLIDAY';
    }
    if (s.cholSet.has(isoDateStr) || a.cholSet.has(isoDateStr)) {
      return 'CHOL_HAMOED';
    }
    return 'REGULAR_WORKDAY';
  }

  function computeTripWorkdaysClient(depIso, retIso) {
    if (!depIso || !retIso) {
      return {
        workplace_vacation_days_cost: 0,
        regular_workdays_count: 0,
        chol_hamoed_workdays_count: 0,
        official_holiday_workdays_saved_count: 0,
        weekend_days_count: 0,
        holiday_or_weekend_days_count: 0
      };
    }
    const span = diffDaysIso(depIso, retIso);
    if (!Number.isFinite(span) || span < 0) {
      return {
        workplace_vacation_days_cost: 0,
        regular_workdays_count: 0,
        chol_hamoed_workdays_count: 0,
        official_holiday_workdays_saved_count: 0,
        weekend_days_count: 0,
        holiday_or_weekend_days_count: 0
      };
    }
    let regCnt = 0;
    let cholCnt = 0;
    let offCnt = 0;
    let wkndCnt = 0;
    for (let i = 0; i <= span; i += 1) {
      const dIso = addDaysIso(depIso, i);
      const bucket = classifyWorkdayClient(dIso);
      if (bucket === 'WEEKEND') wkndCnt += 1;
      else if (bucket === 'OFFICIAL_HOLIDAY') offCnt += 1;
      else if (bucket === 'CHOL_HAMOED') cholCnt += 1;
      else regCnt += 1;
    }
    const cost = Math.round((regCnt * 1.0 + cholCnt * 0.5) * 10) / 10;
    return {
      workplace_vacation_days_cost: cost,
      regular_workdays_count: regCnt,
      chol_hamoed_workdays_count: cholCnt,
      official_holiday_workdays_saved_count: offCnt,
      weekend_days_count: wkndCnt,
      holiday_or_weekend_days_count: offCnt + wkndCnt
    };
  }

  function projectWorkplaceHolidaysClient(schoolYearStr) {
    const parts = String(schoolYearStr || '2026-2027').split('-');
    const y2 = Number(parts[1]) || 2027;
    const hebYear = y2 + 3760;
    const yr = getWorkplaceHolidaySetsClient(hebYear);
    const specs = [
      { code: 'ROSH_HASHANAH', he: 'ראש השנה', en: 'Rosh Hashanah', start: yr.rh1, end: addDaysIso(yr.rh1, 1), status: 'OFFICIAL_HOLIDAY' },
      { code: 'YOM_KIPPUR', he: 'יום הכיפורים', en: 'Yom Kippur', start: addDaysIso(yr.rh1, 9), end: addDaysIso(yr.rh1, 9), status: 'OFFICIAL_HOLIDAY' },
      { code: 'SUKKOT_I', he: 'חג סוכות א׳', en: 'Sukkot I', start: addDaysIso(yr.rh1, 14), end: addDaysIso(yr.rh1, 14), status: 'OFFICIAL_HOLIDAY' },
      { code: 'CHOL_HAMOED_SUKKOT', he: 'חול המועד סוכות', en: 'Chol HaMoed Sukkot', start: addDaysIso(yr.rh1, 15), end: addDaysIso(yr.rh1, 20), status: 'CHOL_HAMOED' },
      { code: 'SIMCHAT_TORAH', he: 'שמיני עצרת / שמחת תורה', en: 'Simchat Torah', start: addDaysIso(yr.rh1, 21), end: addDaysIso(yr.rh1, 21), status: 'OFFICIAL_HOLIDAY' },
      { code: 'PESACH_I', he: 'חג פסח א׳', en: 'Passover I', start: yr.pes1, end: yr.pes1, status: 'OFFICIAL_HOLIDAY' },
      { code: 'CHOL_HAMOED_PESACH', he: 'חול המועד פסח', en: 'Chol HaMoed Pesach', start: addDaysIso(yr.pes1, 1), end: addDaysIso(yr.pes1, 5), status: 'CHOL_HAMOED' },
      { code: 'PESACH_VII', he: 'שביעי של פסח', en: 'Passover VII', start: addDaysIso(yr.pes1, 6), end: addDaysIso(yr.pes1, 6), status: 'OFFICIAL_HOLIDAY' },
      { code: 'YOM_HAATZMAUT', he: 'יום העצמאות', en: 'Independence Day', start: yr.atzmautIso, end: yr.atzmautIso, status: 'OFFICIAL_HOLIDAY' },
      { code: 'SHAVUOT', he: 'חג השבועות', en: 'Shavuot', start: yr.shavuotIso, end: yr.shavuotIso, status: 'OFFICIAL_HOLIDAY' }
    ];
    return specs.map((sp) => {
      const isOff = sp.status === 'OFFICIAL_HOLIDAY';
      const evalCost = computeTripWorkdaysClient(sp.start, sp.end);
      return {
        id: `workplace_${hebYear}_${sp.code}`,
        school_year: schoolYearStr,
        holiday_code: sp.code,
        name_he: sp.he,
        name_en: sp.en,
        start_date: sp.start,
        end_date: sp.end,
        calendar_days: Math.max(1, diffDaysIso(sp.start, sp.end) + 1),
        workplace_status: sp.status,
        workday_cost_per_day: isOff ? 0 : 0.5,
        effective_workdays_cost: evalCost.workplace_vacation_days_cost,
        status_badge_he: isOff ? 'שבתון · 0 ימי חופש' : 'חול המועד · 0.5 יום',
        status_badge_en: isOff ? 'Holiday · 0d' : 'Chol HaMoed · 0.5d'
      };
    });
  }

  function isTupleKeyGreater(a, b) {
    for (let i = 0; i < a.length; i += 1) {
      if (a[i] !== b[i]) return a[i] > b[i];
    }
    return false;
  }

  function computeRecommendedWorkplaceWindowClient(startIso, endIso) {
    const coreDays = Math.max(1, diffDaysIso(startIso, endIso) + 1);
    if (coreDays >= 4) {
      return [startIso, endIso];
    }
    let bestKey = null;
    let bestSpan = [startIso, endIso];
    [4, 5].forEach((length) => {
      for (let offset = 0; offset <= length - coreDays; offset += 1) {
        const ws = addDaysIso(startIso, -offset);
        const we = addDaysIso(ws, length - 1);
        if (we < endIso) continue;
        const ev = computeTripWorkdaysClient(ws, we);
        const cost = Number(ev.workplace_vacation_days_cost || 0);
        const ratio = Math.round((length / Math.max(0.5, cost)) * 100) / 100;
        const weWd = utcWeekdayMon0(we);
        const wsWd = utcWeekdayMon0(ws);
        const wkndEndBonus = weWd === 5 || weWd === 6 ? 1 : 0;
        const nonFriStart = wsWd !== 4 ? 1 : 0;
        const key = [ratio, -cost, length, wkndEndBonus, nonFriStart, -offset];
        if (bestKey === null || isTupleKeyGreater(key, bestKey)) {
          bestKey = key;
          bestSpan = [ws, we];
        }
      }
    });
    return bestSpan;
  }

  function buildUpcomingWorkplaceHolidaysClient(refIso) {
    const curSy = inferSchoolYearForIso(refIso);
    const y1 = Number(curSy.split('-')[0]);
    const upcoming = [];

    CANONICAL_WORKPLACE_ROLLING_HOLIDAYS.forEach((meta) => {
      for (let i = 0; i < 3; i += 1) {
        const syY1 = y1 + i;
        const sy = `${syY1}-${syY1 + 1}`;
        const hebYear = syY1 + 3761;
        const yr = getWorkplaceHolidaySetsClient(hebYear);
        let sIso = null;
        let eIso = null;
        if (meta.code === 'ROSH_HASHANAH') {
          sIso = yr.rh1;
          eIso = addDaysIso(yr.rh1, 1);
        } else if (meta.code === 'YOM_KIPPUR_SUKKOT_BRIDGE') {
          sIso = addDaysIso(yr.rh1, 9);
          eIso = addDaysIso(yr.rh1, 21);
        } else if (meta.code === 'SUKKOT') {
          sIso = addDaysIso(yr.rh1, 14);
          eIso = addDaysIso(yr.rh1, 21);
        } else if (meta.code === 'PESACH') {
          sIso = yr.pes1;
          eIso = addDaysIso(yr.pes1, 6);
        } else if (meta.code === 'YOM_HAATZMAUT') {
          sIso = yr.atzmautIso;
          eIso = yr.atzmautIso;
        } else if (meta.code === 'SHAVUOT') {
          sIso = yr.shavuotIso;
          eIso = yr.shavuotIso;
        }
        if (!sIso || !eIso) continue;
        if (eIso >= refIso) {
          const holidayDays = Math.max(1, diffDaysIso(sIso, eIso) + 1);
          let officialHolidayDays = 0;
          let cholHamoedDays = 0;
          for (let k = 0; k < holidayDays; k += 1) {
            const dIso = addDaysIso(sIso, k);
            if (yr.officialSet.has(dIso)) officialHolidayDays += 1;
            if (yr.cholSet.has(dIso)) cholHamoedDays += 1;
          }
          const coreEval = computeTripWorkdaysClient(sIso, eIso);
          const recSpan = computeRecommendedWorkplaceWindowClient(sIso, eIso);
          const recStart = recSpan[0];
          const recEnd = recSpan[1];
          const recDays = Math.max(1, diffDaysIso(recStart, recEnd) + 1);
          const recEval = computeTripWorkdaysClient(recStart, recEnd);
          const recCost = Number(recEval.workplace_vacation_days_cost || 0);
          const recSaved = Math.round(Math.max(0, recDays - recCost) * 10) / 10;
          const recRatio = Math.round((recDays / Math.max(0.5, recCost)) * 100) / 100;
          const costStr = Number.isInteger(recCost)
            ? String(recCost)
            : String(Math.round(recCost * 10) / 10);
          const costUnitHe = recCost === 1 ? 'יום חופש' : 'ימי חופש';
          const costUnitEn = recCost === 1 ? 'workday' : 'workdays';
          const dayWordHe = recDays === 1 ? 'יום' : 'ימים';
          const dayWordEn = recDays === 1 ? 'day' : 'days';
          const targetYear = Number(sIso.slice(0, 4));
          upcoming.push({
            holiday_code: meta.code,
            name_he: meta.nameHe,
            name_en: meta.nameEn,
            target_year: targetYear,
            school_year: sy,
            start_date: sIso,
            end_date: eIso,
            holiday_days: holidayDays,
            recommended_window_start: recStart,
            recommended_window_end: recEnd,
            recommended_trip_days: recDays,
            recommended_workdays_cost: recCost,
            recommended_workdays_saved: recSaved,
            recommended_efficiency_ratio: recRatio,
            workplace_workdays_cost: Number(coreEval.workplace_vacation_days_cost || 0),
            official_holiday_days: officialHolidayDays,
            chol_hamoed_days: cholHamoedDays,
            is_ongoing: sIso <= refIso && refIso <= eIso,
            calendar_mode: 'WORKPLACE',
            label_he: `${meta.nameHe} ${targetYear} (${recDays} ${dayWordHe} · ${costStr} ${costUnitHe})`,
            label_en: `${meta.nameEn} ${targetYear} (${recDays} ${dayWordEn} · ${costStr} ${costUnitEn})`
          });
          break;
        }
      }
    });

    upcoming.sort((a, b) => {
      if (a.start_date !== b.start_date) return a.start_date < b.start_date ? -1 : 1;
      if (a.end_date !== b.end_date) return a.end_date < b.end_date ? -1 : 1;
      if (a.holiday_days !== b.holiday_days) return a.holiday_days - b.holiday_days;
      return a.holiday_code < b.holiday_code ? -1 : 1;
    });
    return upcoming;
  }

  function isTlvYomKippurClosureClient(dateIso) {
    if (!dateIso || dateIso.length < 10) return false;
    const yr = Number(dateIso.slice(0, 4));
    if (!Number.isFinite(yr)) return false;
    const rh1 = roshHashanahIso(yr + 3761);
    const ykEve = addDaysIso(rh1, 8);
    const ykDay = addDaysIso(rh1, 9);
    return dateIso === ykEve || dateIso === ykDay;
  }

  function detectMergedWorkplaceHolidaysClient(startIso, endIso) {
    if (!startIso || !endIso || endIso < startIso) return [];
    const sYear = Number(startIso.slice(0, 4));
    const eYear = Number(endIso.slice(0, 4));
    const hebYears = Array.from(
      new Set([sYear + 3760, sYear + 3761, eYear + 3760, eYear + 3761])
    ).sort((a, b) => a - b);
    const seen = new Set();
    const found = [];
    hebYears.forEach((hebY) => {
      const yr = getWorkplaceHolidaySetsClient(hebY);
      const specs = [
        { code: 'ROSH_HASHANAH', name_he: 'ראש השנה', name_en: 'Rosh Hashanah', short_name_he: 'ראש השנה', short_name_en: 'Rosh Hashanah', start_date: yr.rh1, end_date: addDaysIso(yr.rh1, 1), is_stay_abroad_holiday: false },
        { code: 'YOM_KIPPUR', name_he: 'יום כיפור (שהייה בחו״ל)', name_en: 'Yom Kippur (abroad)', short_name_he: 'יום כיפור', short_name_en: 'Yom Kippur', start_date: addDaysIso(yr.rh1, 9), end_date: addDaysIso(yr.rh1, 9), is_stay_abroad_holiday: true },
        { code: 'SUKKOT', name_he: 'סוכות', name_en: 'Sukkot', short_name_he: 'סוכות', short_name_en: 'Sukkot', start_date: addDaysIso(yr.rh1, 14), end_date: addDaysIso(yr.rh1, 21), is_stay_abroad_holiday: false },
        { code: 'PESACH', name_he: 'פסח', name_en: 'Passover', short_name_he: 'פסח', short_name_en: 'Passover', start_date: yr.pes1, end_date: addDaysIso(yr.pes1, 6), is_stay_abroad_holiday: false },
        { code: 'YOM_HAATZMAUT', name_he: 'יום העצמאות', name_en: 'Independence Day', short_name_he: 'יום העצמאות', short_name_en: 'Independence Day', start_date: yr.atzmautIso, end_date: yr.atzmautIso, is_stay_abroad_holiday: false },
        { code: 'SHAVUOT', name_he: 'שבועות', name_en: 'Shavuot', short_name_he: 'שבועות', short_name_en: 'Shavuot', start_date: yr.shavuotIso, end_date: yr.shavuotIso, is_stay_abroad_holiday: false }
      ];
      specs.forEach((sp) => {
        if (sp.start_date <= endIso && sp.end_date >= startIso) {
          const key = `${sp.code}:${sp.start_date}`;
          if (!seen.has(key)) {
            seen.add(key);
            found.push(sp);
          }
        }
      });
    });
    found.sort((a, b) => (a.start_date !== b.start_date ? (a.start_date < b.start_date ? -1 : 1) : (a.code < b.code ? -1 : 1)));
    return found;
  }

  function computeRecommendedMegaBridgeWindowClient(code, startIso, endIso, constituents) {
    const reqSet = new Set(constituents || []);
    const recRange = WORKPLACE_RECOMMENDED_NIGHTS_CLIENT[code] || [10, 16];
    const yr = Number(startIso.slice(0, 4));
    const rh1 = roshHashanahIso(yr + 3761);
    const ykDay = addDaysIso(rh1, 9);
    let bestKey = null;
    let bestSpan = null;
    for (let ds = -3; ds <= 1; ds += 1) {
      const ws = addDaysIso(startIso, ds);
      if (isTlvYomKippurClosureClient(ws) || utcWeekdayMon0(ws) === 5) continue;
      for (let de = -2; de <= 3; de += 1) {
        const we = addDaysIso(endIso, de);
        if (we <= ws) continue;
        if (isTlvYomKippurClosureClient(we) || utcWeekdayMon0(we) === 5) continue;
        const nights = diffDaysIso(ws, we);
        const merged = detectMergedWorkplaceHolidaysClient(ws, we);
        const foundCodes = new Set(merged.map((m) => m.code));
        let ok = true;
        reqSet.forEach((reqCode) => {
          if (!foundCodes.has(reqCode)) ok = false;
        });
        if (!ok) continue;
        if (reqSet.has('YOM_KIPPUR') && !(ws < ykDay && ykDay < we)) continue;
        const ev = computeTripWorkdaysClient(ws, we);
        const days = nights + 1;
        const cost = Number(ev.workplace_vacation_days_cost || 0);
        const saved = Math.round(Math.max(0, days - cost) * 10) / 10;
        const ratio = Math.round((days / Math.max(0.5, cost)) * 100) / 100;
        const inRec = nights >= recRange[0] && nights <= recRange[1] ? 1 : 0;
        const prefSpan = ws <= startIso && we >= addDaysIso(endIso, -1) ? 1 : 0;
        const key = [inRec, prefSpan, ratio, saved, -cost, nights];
        if (bestKey === null || isTupleKeyGreater(key, bestKey)) {
          bestKey = key;
          bestSpan = [ws, we];
        }
      }
    }
    if (bestSpan) return bestSpan;
    let wsFb = startIso;
    while (isTlvYomKippurClosureClient(wsFb) || utcWeekdayMon0(wsFb) === 5) {
      wsFb = addDaysIso(wsFb, -1);
    }
    let weFb = endIso;
    while (isTlvYomKippurClosureClient(weFb) || utcWeekdayMon0(weFb) === 5) {
      weFb = addDaysIso(weFb, 1);
    }
    return [wsFb, weFb];
  }

  function buildUpcomingWorkplaceCatalogClient(refIso) {
    const curSy = inferSchoolYearForIso(refIso);
    const y1 = Number(curSy.split('-')[0]);
    const refYear = Number(refIso.slice(0, 4));
    const winEnd = `${refYear + 1}${refIso.slice(4)}`;

    const buildItem = (meta, groupId) => {
      for (let i = 0; i < 3; i += 1) {
        const syY1 = y1 + i;
        const sy = `${syY1}-${syY1 + 1}`;
        const hebYear = syY1 + 3761;
        const yr = getWorkplaceHolidaySetsClient(hebYear);
        let sIso = null;
        let eIso = null;
        if (meta.code === 'ROSH_HASHANAH') {
          sIso = yr.rh1;
          eIso = addDaysIso(yr.rh1, 1);
        } else if (meta.code === 'FULL_TISHREI') {
          sIso = yr.rh1;
          eIso = addDaysIso(yr.rh1, 21);
        } else if (meta.code === 'ROSH_HASHANAH_KIPPUR_BRIDGE') {
          sIso = yr.rh1;
          eIso = addDaysIso(yr.rh1, 9);
        } else if (meta.code === 'YOM_KIPPUR_SUKKOT_BRIDGE') {
          sIso = addDaysIso(yr.rh1, 9);
          eIso = addDaysIso(yr.rh1, 21);
        } else if (meta.code === 'SUKKOT') {
          sIso = addDaysIso(yr.rh1, 14);
          eIso = addDaysIso(yr.rh1, 21);
        } else if (meta.code === 'PESACH') {
          sIso = yr.pes1;
          eIso = addDaysIso(yr.pes1, 6);
        } else if (meta.code === 'YOM_HAATZMAUT') {
          sIso = yr.atzmautIso;
          eIso = yr.atzmautIso;
        } else if (meta.code === 'SHAVUOT') {
          sIso = yr.shavuotIso;
          eIso = yr.shavuotIso;
        }
        if (!sIso || !eIso || eIso < refIso) continue;
        const holidayDays = Math.max(1, diffDaysIso(sIso, eIso) + 1);
        const coreEval = computeTripWorkdaysClient(sIso, eIso);
        const isMega = groupId === 'MEGA_BRIDGES';
        const recSpan = isMega
          ? computeRecommendedMegaBridgeWindowClient(meta.code, sIso, eIso, meta.constituents)
          : computeRecommendedWorkplaceWindowClient(sIso, eIso);
        let recStart = recSpan[0];
        let recEnd = recSpan[1];
        while (isTlvYomKippurClosureClient(recStart)) recStart = addDaysIso(recStart, -1);
        while (isTlvYomKippurClosureClient(recEnd)) recEnd = addDaysIso(recEnd, 1);
        const recDays = Math.max(1, diffDaysIso(recStart, recEnd) + 1);
        const recRange = WORKPLACE_RECOMMENDED_NIGHTS_CLIENT[meta.code] || [4, 7];
        const recEval = computeTripWorkdaysClient(recStart, recEnd);
        const recCost = Number(recEval.workplace_vacation_days_cost || 0);
        const recSaved = Math.round(Math.max(0, recDays - recCost) * 10) / 10;
        const recRatio = Math.round((recDays / Math.max(0.5, recCost)) * 100) / 100;
        const merged = detectMergedWorkplaceHolidaysClient(recStart, recEnd);
        const costStr = Number.isInteger(recCost) ? String(recCost) : String(Math.round(recCost * 10) / 10);
        const targetYear = Number(sIso.slice(0, 4));
        return {
          id: `workplace_${hebYear}_${meta.code}`,
          holiday_code: meta.code,
          holiday_group: groupId,
          is_mega_vacation: isMega,
          name_he: meta.nameHe,
          name_en: meta.nameEn,
          target_year: targetYear,
          school_year: sy,
          start_date: sIso,
          end_date: eIso,
          holiday_days: holidayDays,
          recommended_window_start: recStart,
          recommended_window_end: recEnd,
          recommended_trip_days: recDays,
          recommended_min_nights: recRange[0],
          recommended_max_nights: recRange[1],
          recommended_workdays_cost: recCost,
          recommended_workdays_saved: recSaved,
          recommended_efficiency_ratio: recRatio,
          workplace_workdays_cost: Number(coreEval.workplace_vacation_days_cost || 0),
          merged_holidays: merged,
          includes_yom_kippur_abroad: merged.some((m) => Boolean(m.is_stay_abroad_holiday)),
          is_ongoing: sIso <= refIso && refIso <= eIso,
          calendar_mode: 'WORKPLACE',
          label_he: `${meta.nameHe} ${targetYear} (${recDays} ${recDays === 1 ? 'יום' : 'ימים'} · ${costStr} ${recCost === 1 ? 'יום חופש' : 'ימי חופש'})`,
          label_en: `${meta.nameEn} ${targetYear} (${recDays} ${recDays === 1 ? 'day' : 'days'} · ${costStr} ${recCost === 1 ? 'workday' : 'workdays'})`
        };
      }
      return null;
    };

    const individualItems = WORKPLACE_INDIVIDUAL_HOLIDAYS_CLIENT
      .map((m) => buildItem(m, 'INDIVIDUAL_HOLIDAYS'))
      .filter(Boolean)
      .sort((a, b) => (a.start_date !== b.start_date ? (a.start_date < b.start_date ? -1 : 1) : (a.holiday_code < b.holiday_code ? -1 : 1)));

    const megaItems = WORKPLACE_MEGA_BRIDGE_HOLIDAYS_CLIENT
      .map((m) => ({ prio: m.prio, item: buildItem(m, 'MEGA_BRIDGES') }))
      .filter((x) => Boolean(x.item))
      .sort((a, b) => (a.item.target_year !== b.item.target_year ? a.item.target_year - b.item.target_year : a.prio - b.prio))
      .map((x) => x.item);

    const bestYearOption = {
      id: 'workplace_best_year_maximizer',
      holiday_code: 'BEST_YEAR_MAXIMIZER',
      holiday_group: 'BEST_YEAR',
      is_mega_vacation: false,
      is_best_year_maximizer: true,
      name_he: '✨ החופשה הכי משתלמת בשנה הקרובה',
      name_en: '✨ Best Value Vacation This Year',
      label_he: '✨ החופשה הכי משתלמת בשנה הקרובה',
      label_en: '✨ Best Value Vacation This Year',
      subtitle_he: 'סורק את כל חגי המשק ואיחודי החגים בשנה הקרובה',
      subtitle_en: 'Scans all Israeli workplace holidays & bridges over the next 12 months',
      start_date: refIso,
      end_date: winEnd,
      target_year: refYear + 1,
      recommended_window_start: refIso,
      recommended_window_end: winEnd,
      recommended_min_nights: 3,
      recommended_max_nights: 15,
      merged_holidays: [],
      includes_yom_kippur_abroad: false,
      calendar_mode: 'WORKPLACE'
    };

    return {
      best_year_option: bestYearOption,
      holiday_groups: [
        {
          group_id: 'INDIVIDUAL_HOLIDAYS',
          label_he: 'חגי משק בודדים',
          label_en: 'Individual Market Holidays',
          items: individualItems
        },
        {
          group_id: 'MEGA_BRIDGES',
          label_he: 'מגה-חופשות ואיחודי חגים',
          label_en: 'Mega-Vacations & Holiday Bridges',
          items: megaItems
        }
      ],
      catalog_count: individualItems.length + megaItems.length,
      catalog_items: [...individualItems, ...megaItems]
    };
  }

  function formatCompactDateRange(startIso, endIso, isHe) {
    if (!startIso || !endIso) return '';
    const sParts = String(startIso).slice(0, 10).split('-').map(Number);
    const eParts = String(endIso).slice(0, 10).split('-').map(Number);
    if (sParts.length !== 3 || eParts.length !== 3) return `${startIso}–${endIso}`;
    const [sy, sm, sd] = sParts;
    const [ey, em, ed] = eParts;
    const months = isHe ? SHORT_MONTHS_HE : SHORT_MONTHS_EN;
    const sMon = months[(sm - 1) % 12] || String(sm);
    const eMon = months[(em - 1) % 12] || String(em);
    if (sy === ey && sm === em) {
      return isHe ? `${sd}–${ed} ב${sMon} ${sy}` : `${sMon} ${sd}–${ed}, ${sy}`;
    }
    if (sy === ey) {
      return isHe ? `${sd} ב${sMon} – ${ed} ב${eMon} ${sy}` : `${sMon} ${sd} – ${eMon} ${ed}, ${sy}`;
    }
    return isHe ? `${sd} ב${sMon} ${sy} – ${ed} ב${eMon} ${ey}` : `${sMon} ${sd}, ${sy} – ${eMon} ${ed}, ${ey}`;
  }

  function formatHolidayDayMonthRange(startIso, endIso, isHe) {
    if (!startIso || !endIso) return '';
    const sParts = String(startIso).slice(0, 10).split('-').map(Number);
    const eParts = String(endIso).slice(0, 10).split('-').map(Number);
    if (sParts.length !== 3 || eParts.length !== 3) return '';
    const [, sm, sd] = sParts;
    const [, em, ed] = eParts;
    if (!sm || !sd || !em || !ed) return '';
    const months = isHe ? SHORT_MONTHS_HE_WITH_BET : SHORT_MONTHS_EN;
    const sMon = months[(sm - 1) % 12] || String(sm);
    const eMon = months[(em - 1) % 12] || String(em);
    if (sm === em && sd === ed) {
      return isHe ? `${sd} ${sMon}` : `${sMon} ${sd}`;
    }
    if (sm === em) {
      return isHe ? `${sd}–${ed} ${sMon}` : `${sMon} ${sd}–${ed}`;
    }
    return isHe ? `${sd} ${sMon} – ${ed} ${eMon}` : `${sMon} ${sd} – ${eMon} ${ed}`;
  }

  function formatHolidayOptionLabel(h, isHe) {
    if (!h) return '';
    const base = String(isHe ? (h.label_he || h.name_he || '') : (h.label_en || h.name_en || '')).trim();
    if (!base || h.holiday_code === 'BEST_YEAR_MAXIMIZER') return base;
    const isWp = h.calendar_mode === 'WORKPLACE';
    const startIso = isWp ? (h.recommended_window_start || h.start_date) : h.start_date;
    const endIso = isWp ? (h.recommended_window_end || h.end_date) : h.end_date;
    if (!startIso || !endIso) return base;
    if (
      h.holiday_code === 'SUMMER_JUNE_20_30' &&
      String(startIso).slice(5, 10) === '06-20' &&
      String(endIso).slice(5, 10) === '06-30'
    ) {
      return base;
    }
    const rangeTxt = formatHolidayDayMonthRange(startIso, endIso, isHe);
    return rangeTxt ? `${base} · ${rangeTxt}` : base;
  }

  function projectSchoolYearPeriods(schoolYearStr) {
    if (BUNDLED_SCHOOL_YEAR_PERIODS[schoolYearStr]) {
      return BUNDLED_SCHOOL_YEAR_PERIODS[schoolYearStr];
    }
    const parts = schoolYearStr.split('-');
    const y2 = Number(parts[1]);
    const hebYear = y2 + 3760;

    const rh1 = roshHashanahIso(hebYear);
    const rhStart = addDaysIso(rh1, -1);
    const rhEnd = addDaysIso(rh1, 1);
    const ykEve = addDaysIso(rh1, 8);
    const sukkotK9End = addDaysIso(rh1, 21);
    const sukkot1012End = addDaysIso(rh1, 22);

    const rhNext = roshHashanahIso(hebYear + 1);
    const yearLen = diffDaysIso(rh1, rhNext);
    const hanOffset = yearLen % 10 === 5 ? 85 : 84;
    const hanStart = addDaysIso(rh1, hanOffset);
    const hanEnd = addDaysIso(hanStart, 6);

    const pesach1 = addDaysIso(rhNext, -163);
    const purimStart = addDaysIso(pesach1, -30);
    const purimEnd = addDaysIso(pesach1, -29);
    const pesachStart = addDaysIso(pesach1, -9);
    const pesachEnd = addDaysIso(pesach1, 6);
    const pesachDaycareStart = addDaysIso(pesach1, -1);

    const fifthIyar = addDaysIso(pesach1, 20);
    const wdIyar = utcWeekdayMon0(fifthIyar);
    let atzmautIso = fifthIyar;
    if (wdIyar === 4) atzmautIso = addDaysIso(fifthIyar, -1);
    else if (wdIyar === 5) atzmautIso = addDaysIso(fifthIyar, -2);
    else if (wdIyar === 0) atzmautIso = addDaysIso(fifthIyar, 1);

    const shavuotStart = addDaysIso(pesach1, 49);
    const shavuotEnd = addDaysIso(pesach1, 50);

    const june20Iso = `${y2}-06-20`;
    const wdJun20 = utcWeekdayMon0(june20Iso);
    let summer712Start = `${y2}-06-21`;
    if (wdJun20 === 5) summer712Start = `${y2}-06-19`;
    else if (wdJun20 === 4) summer712Start = `${y2}-06-20`;

    return [
      { code: 'ROSH_HASHANAH', start: rhStart, end: rhEnd, fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'YOM_KIPPUR_SUKKOT', start: ykEve, end: sukkotK9End, fws: ALL_8_FRAMEWORKS, overrides: { HIGH_SCHOOL_10_12: [ykEve, sukkot1012End] } },
      { code: 'HANUKKAH', start: hanStart, end: hanEnd, fws: K12_NO_DAYCARE, overrides: {} },
      { code: 'PURIM', start: purimStart, end: purimEnd, fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'PESACH', start: pesachStart, end: pesachEnd, fws: ALL_8_FRAMEWORKS, overrides: { DAYCARE_SUPERVISED: [pesachDaycareStart, pesachEnd] } },
      { code: 'YOM_HAATZMAUT', start: atzmautIso, end: atzmautIso, fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'SHAVUOT', start: shavuotStart, end: shavuotEnd, fws: ALL_8_FRAMEWORKS, overrides: {} },
      { code: 'SUMMER_JUNE_20_30', start: summer712Start, end: `${y2}-06-30`, fws: ['MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12'], overrides: {} },
      { code: 'SUMMER_JULY', start: `${y2}-07-01`, end: `${y2}-07-31`, fws: ['MUNICIPAL_GAN', 'ELEMENTARY_1_3', 'ELEMENTARY_4_6', 'MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12', 'RELIGIOUS_HAREDI'], overrides: {} },
      { code: 'SUMMER_AUGUST', start: `${y2}-08-01`, end: `${y2}-08-31`, fws: ALL_8_FRAMEWORKS, overrides: { DAYCARE_SUPERVISED: [`${y2}-08-09`, `${y2}-08-31`], SPECIAL_ED: [`${y2}-08-16`, `${y2}-08-31`] } }
    ];
  }

  function buildUpcomingHolidaysClient(refIso, profileObj) {
    const curSy = inferSchoolYearForIso(refIso);
    const y1 = Number(curSy.split('-')[0]);
    const schoolYears = [`${y1}-${y1 + 1}`, `${y1 + 1}-${y1 + 2}`, `${y1 + 2}-${y1 + 3}`];
    const childFws = new Set(
      ((profileObj && profileObj.children) || [])
        .map((c) => c && c.framework_type)
        .filter(Boolean)
    );

    const upcoming = [];
    CANONICAL_ROLLING_HOLIDAYS.forEach((meta) => {
      const srcCode =
        meta.code === 'YOM_KIPPUR_SUKKOT_BRIDGE' || meta.code === 'SUKKOT'
          ? 'YOM_KIPPUR_SUKKOT'
          : meta.code;

      for (let i = 0; i < schoolYears.length; i += 1) {
        const sy = schoolYears[i];
        const periods = projectSchoolYearPeriods(sy);
        const period = periods.find((p) => p.code === srcCode);
        if (!period) continue;

        const fwWindows = period.fws.map((fw) => {
          const ov = period.overrides && period.overrides[fw];
          return {
            fw,
            start: ov ? ov[0] : period.start,
            end: ov ? ov[1] : period.end
          };
        });
        let relevant =
          childFws.size > 0 ? fwWindows.filter((w) => childFws.has(w.fw)) : fwWindows;
        if (relevant.length === 0) relevant = fwWindows;

        const starts = relevant.map((w) => w.start).sort();
        const ends = relevant.map((w) => w.end).sort();
        let sIso =
          meta.code === 'SUMMER_AUGUST' && childFws.size > 0
            ? starts[starts.length - 1]
            : starts[0];
        const eIso = ends[ends.length - 1];
        if (meta.code === 'SUKKOT') {
          const shifted = addDaysIso(sIso, 5);
          sIso = shifted <= eIso ? shifted : eIso;
        }

        if (eIso >= refIso) {
          const holidayDays = Math.max(1, diffDaysIso(sIso, eIso) + 1);
          const targetYear = Number(sIso.slice(0, 4));
          const dayWordHe = holidayDays === 1 ? 'יום' : 'ימים';
          const dayWordEn = holidayDays === 1 ? 'day' : 'days';
          upcoming.push({
            holiday_code: meta.code,
            name_he: meta.nameHe,
            name_en: meta.nameEn,
            target_year: targetYear,
            school_year: sy,
            start_date: sIso,
            end_date: eIso,
            holiday_days: holidayDays,
            label_he: `${meta.nameHe} ${targetYear} (${holidayDays} ${dayWordHe})`,
            label_en: `${meta.nameEn} ${targetYear} (${holidayDays} ${dayWordEn})`
          });
          break;
        }
      }
    });

    upcoming.sort((a, b) => {
      if (a.start_date !== b.start_date) return a.start_date < b.start_date ? -1 : 1;
      if (a.end_date !== b.end_date) return a.end_date < b.end_date ? -1 : 1;
      if (a.holiday_days !== b.holiday_days) return a.holiday_days - b.holiday_days;
      return a.holiday_code < b.holiday_code ? -1 : 1;
    });
    return upcoming;
  }

  function createCleanGuestProfile() {
    return {
      id: 'guest-ephemeral',
      profile_name: '',
      adults_count: 2,
      matmid_points_balance: 0,
      has_flycard: false,
      flycard_tier: 'NONE',
      flycard_companion_vouchers: 0,
      point_valuation_usd: 0.016,
      preferred_currency: 'USD',
      children: [],
      passenger_loyalty_wallets: []
    };
  }

  function isWorkplaceModeProfile(profileObj) {
    return !profileObj || !Array.isArray(profileObj.children) || profileObj.children.length === 0;
  }

  function generateClientChildId() {
    if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
      return `child-${crypto.randomUUID()}`;
    }
    return `child-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;
  }

  const ONE_WAY_FLEX_OPTIONS = [0, 1, 3, 7];
  const DEFAULT_ONE_WAY_FLEX_DAYS = 3;
  const MAX_ONE_WAY_WINDOW_DAYS = 31;
  const ONE_WAY_UI_STATE_KEY = 'fvp_oneway_ui_state_v1';

  const state = {
    locale: 'he',
    dir: 'rtl',
    dateSelectionMode: 'SPECIFIC_DATES',
    dateWindowMode: 'EXACT',
    flexWindowStart: null,
    flexWindowEnd: null,
    flexWindowGranularity: 'MONTHS',
    flexDurationPreset: 'WEEK',
    flexMinNights: 6,
    flexMaxNights: 8,
    flexPopoverNoticeHe: '',
    flexPopoverNoticeEn: '',
    flexMonthPickAnchor: null,
    smartPreset: 'BEST_YEAR_MAXIMIZER',
    weekendFlexDays: 1,
    weekendTimeframe: null,
    lastSearchDemandContext: null,
    searchDirection: 'ROUND_TRIP',
    lastOneWayDirection: 'OUTBOUND_ONLY',
    savedRoundTripDates: null,
    savedOneWayDates: null,
    oneWayTargetDate: null,
    oneWayFlexDays: DEFAULT_ONE_WAY_FLEX_DAYS,
    totalProposalsBeforeCap: 0,
    twoWayProposalsBeforeCap: 0,
    airlineSelectionMode: 'EL_AL_ONLY',
    selectedVacationTypes: [],
    selectedCabins: [],
    weatherFilterMode: 'SOFT_PRIORITIZE',
    weatherFallbackMessageHe: null,
    validationErrorHe: null,
    validationErrorEn: null,
    isCalendarVisible: false,
    isSearchFiltersOpen: false,
    searchFiltersOpenedAsDesktop: null,
    isProfileSheetOpen: false,
    profileSheetView: null,
    isAuthPopoverOpen: false,
    desktopMenuMode: 'closed',
    isDesktopMenuOpen: false,
    isMobileMoreOpen: false,
    activeMobileTab: 'search',
    isBookingHandoffOpen: false,
    bookingHandoffProposal: null,
    bookingHandoffDirection: null,
    lastOutboundBookingProposalId: null,
    awardHelpStripOpen: false,
    isSharePlanOpen: false,
    sharePlanProposal: null,
    sharePlanEmailSending: false,
    sharePlanStatusType: null,
    sharePlanStatusHe: '',
    sharePlanStatusEn: '',
    sharePlanFallbackGmailUrl: '',
    sharePlanRecipientValue: '',
    sharePlanNoteValue: '',
    sharePlanPdfBusy: false,
    sharePlanPdfNoticeHe: '',
    sharePlanPdfNoticeEn: '',
    sharePlanCopyDone: false,
    isTuesdayDealOpen: false,
    tuesdayDealStatus: null,
    tuesdayDealFeatureToggleBusy: false,
    tuesdayDealLoading: false,
    tuesdayDealSyncing: false,
    tuesdayDealFeedbackType: null,
    tuesdayDealFeedbackHe: '',
    tuesdayDealFeedbackEn: '',
    tuesdayDealPasteDraft: '',
    tuesdayDealCabinFilter: 'ALL',
    tuesdayPrefillNoticeHe: '',
    tuesdayPrefillNoticeEn: '',
    tuesdayDealRoundTripOnly: false,
    tuesdayPrefillDestinationIata: null,
    tuesdayPrefillCabin: null,
    tuesdayPrefillStartIso: null,
    tuesdayPrefillEndIso: null,
    visibleRenderableProposals: [],
    hasExecutedSearch: false,
    hasEverExecutedSearch: false,
    lastExecutedSearchSnapshot: null,
    isSearchDirty: false,
    lastActiveMobileZone: 'zone-search',
    isDestPickerOpen: false,
    isDateRangePickerOpen: false,
    dateRangeActiveField: 'dep',
    dateRangeHoverIso: null,
    dateRangeDraftDep: null,
    dateRangeDraftRet: null,
    dateRangeViewYear: null,
    dateRangeViewMonth: null,
    dateRangeLastWide: null,
    destFilterQuery: '',
    selectedDestinations: [],
    showAllProposals: false,
    sortBy: 'RECOMMENDED',
    ignorePointsBudget: false,
    pointsBudgetFilteredCount: 0,
    flycardUnlockableCount: 0,
    activeHasFlycard: false,
    activeMatmidPointsBalance: 0,
    flycardUndoState: null,
    auth: {
      authenticated: false,
      isAdmin: false,
      oauthConfigured: false,
      emailShareConfigured: false,
      testMode: false,
      csrfToken: null,
      user: null
    },
    adminBonusSync: null,
    inventoryLastSyncedAt: null,
    isInventoryStale: null,
    isAdminSyncExpanded: true,
    isAdminSyncRefreshing: false,
    notificationsOptIn: false,
    marketingOptIn: false,
    marketingStatus: 'UNSET',
    marketingBannerDismissed: false,
    marketingTopics: {
      tuesday_deals: true,
      hot_drops: true,
      holidays_weekends: true
    },
    marketingBusy: false,
    authNoticeHe: null,
    authNoticeEn: null,
    saveFeedbackHe: null,
    saveFeedbackEn: null,
    profileSaveErrorHe: null,
    profileSaveErrorEn: null,
    confirmingDeleteProfile: false,
    profile: createCleanGuestProfile(),
    profileDirty: false,
    lastSearchProfile: null,
    lastSearchCalendarMode: 'WORKPLACE',
    lastPlanningMode: 'workplace',
    upcomingHolidays: [],
    workplaceCatalog: null,
    maxWorkdaysOffBudget: null,
    workdaysBudgetExceeded: false,
    activeHolidayGroup: null,
    userSelectedHoliday: false,
    userEditedMaxNights: false,
    userEditedMinNights: false,
    userEditedManualDates: false,
    calendarData: null,
    proposals: [],
    isSearching: false,
    searchLoadingVisible: false,
    searchLoadingMode: 'skeleton',
    searchLoadingKind: 'SPECIFIC_DATES',
    searchLoadingStage: 'initial',
    searchLoadingCancelVisible: false,
    inFlightSearchSnapshot: null,
    guestPersonalizeBannerDismissed: (() => {
      try {
        return typeof sessionStorage !== 'undefined' &&
          sessionStorage.getItem('fvp_guest_personalize_dismissed') === '1';
      } catch (_err) {
        return false;
      }
    })()
  };

  let latestSearchSeq = 0;
  let latestHolidayFetchSeq = 0;
  let activeSearchAbortController = null;
  let activeSearchCancelContext = null;
  const searchLoadingTimers = {
    reveal: null,
    cancel: null,
    slow: null,
    extended: null
  };
  const SEARCH_LOADING_REVEAL_DELAY_MS = 150;
  const SEARCH_LOADING_CANCEL_DELAY_MS = 2500;
  const SEARCH_LOADING_SLOW_DELAY_MS = 3000;
  const SEARCH_LOADING_EXTENDED_DELAY_MS = 8000;

  function clearSearchLoadingTimers() {
    Object.keys(searchLoadingTimers).forEach((k) => {
      if (searchLoadingTimers[k] !== null) {
        clearTimeout(searchLoadingTimers[k]);
        searchLoadingTimers[k] = null;
      }
    });
  }

  function getSearchLoadingCopy(kind, stage, isHe) {
    const k = String(kind || 'SPECIFIC_DATES').toUpperCase();
    let title = isHe
      ? 'מחפש חופשות ומושבי בונוס...'
      : 'Searching vacations and bonus seats...';
    let sub = isHe
      ? 'בודק זמינות מושבי בונוס ליעדים ולתאריכים שנבחרו'
      : 'Checking bonus seat availability for your destinations and dates';

    if (k === 'BEST_YEAR_MAXIMIZER') {
      title = isHe
        ? 'מחפש את החופשה הכי משתלמת בשנה הקרובה...'
        : 'Finding the best-value vacation this year...';
      sub = isHe
        ? 'סורק את כל החגים, הגשרים ומושבי הבונוס הזמינים'
        : 'Scanning upcoming holidays, bridges, and open bonus seats';
    } else if (k === 'WEEKEND_GETAWAY') {
      title = isHe
        ? 'מחפש סופ״שים עם מושבי בונוס...'
        : 'Scanning upcoming weekends for bonus seats...';
      sub = isHe
        ? 'בודק חלונות סופ״ש פנויים ביעדים שנבחרו'
        : 'Checking open weekend windows across selected destinations';
    } else if (k === 'FLEXIBLE_RANGE') {
      title = isHe
        ? 'סורק את כל התאריכים בטווח שבחרת...'
        : 'Scanning every date in your flexible window...';
      sub = isHe
        ? 'משווה שילובי יציאה וחזרה עם מושבי בונוס זמינים'
        : 'Comparing departure and return combinations with open bonus seats';
    } else if (k === 'ONE_WAY_SEARCH') {
      title = isHe
        ? 'מחפש טיסות בונוס בכיוון אחד...'
        : 'Searching one-way bonus flights...';
      sub = isHe
        ? 'בודק מושבים פנויים בחלון התאריכים שנבחר'
        : 'Checking open seats in the selected date window';
    } else if (k === 'HOLIDAY_PICKER') {
      title = isHe
        ? 'מחפש חופשות ומושבי בונוס לחג שנבחר...'
        : 'Searching vacations and bonus seats for this holiday...';
      sub = isHe
        ? 'מדרג תאריכים וגשרים עם מינימום ימי חופש'
        : 'Ranking dates and bridges with minimum workdays off';
    }

    if (stage === 'extended') {
      sub = isHe
        ? 'לוקח קצת יותר זמן מהרגיל — עדיין עובד על התוצאות...'
        : 'Taking a little longer than usual — still working on your results...';
    } else if (stage === 'slow') {
      sub = isHe
        ? 'החיפוש סורק הרבה יעדים ותאריכים — עוד כמה רגעים...'
        : 'Scanning many destinations and dates — just a few more moments...';
    }

    return {
      title,
      sub,
      cancelLabel: isHe ? 'ביטול' : 'Cancel'
    };
  }

  function buildSearchSkeletonsHtml() {
    const card = `
      <div class="proposal-skeleton-card" aria-hidden="true">
        <div class="proposal-skeleton-main">
          <div class="skeleton-row skeleton-row-head">
            <span class="skeleton-bar skeleton-bar-title"></span>
            <span class="skeleton-bar skeleton-bar-pill"></span>
          </div>
          <div class="skeleton-row">
            <span class="skeleton-bar skeleton-bar-route"></span>
          </div>
          <div class="skeleton-row skeleton-row-chips">
            <span class="skeleton-bar skeleton-bar-chip"></span>
            <span class="skeleton-bar skeleton-bar-chip skeleton-bar-chip-sm"></span>
            <span class="skeleton-bar skeleton-bar-chip"></span>
          </div>
        </div>
        <div class="proposal-skeleton-stub">
          <span class="skeleton-bar skeleton-bar-score"></span>
          <span class="skeleton-bar skeleton-bar-meta"></span>
          <span class="skeleton-bar skeleton-bar-cta"></span>
        </div>
      </div>
    `;
    return card + card;
  }

  function renderSearchLoadingUi() {
    const isHe = state.locale === 'he';
    const zoneResults = document.getElementById('zone-results');
    const statusEl = document.getElementById('search-loading-status');
    const container = document.getElementById('proposals-container');
    const mobileResultsBtn = document.getElementById('btn-mobile-dock-results');

    const active = Boolean(state.isSearching);
    const visible = Boolean(active && state.searchLoadingVisible);

    if (zoneResults) {
      zoneResults.classList.toggle('is-searching', active);
      if (active) {
        zoneResults.setAttribute('aria-busy', 'true');
      } else {
        zoneResults.removeAttribute('aria-busy');
      }
    }

    if (mobileResultsBtn) {
      mobileResultsBtn.classList.toggle('is-searching', active);
    }

    if (statusEl) {
      if (visible) {
        const copy = getSearchLoadingCopy(state.searchLoadingKind, state.searchLoadingStage, isHe);
        const cancelHiddenAttr = state.searchLoadingCancelVisible ? '' : ' hidden';
        statusEl.hidden = false;
        statusEl.setAttribute('data-loading-stage', state.searchLoadingStage || 'initial');
        statusEl.setAttribute('data-loading-kind', state.searchLoadingKind || 'SPECIFIC_DATES');
        statusEl.innerHTML = `
          <div class="search-loading-track" aria-hidden="true">
            <span class="search-loading-track-bar"></span>
          </div>
          <div class="search-loading-body">
            <span class="search-loading-spinner" aria-hidden="true"></span>
            <div class="search-loading-copy">
              <strong class="search-loading-title">${escapeHtml(copy.title)}</strong>
              <p class="search-loading-sub">${escapeHtml(copy.sub)}</p>
            </div>
            <button
              type="button"
              class="btn-secondary btn-compact-action search-loading-cancel-btn"
              id="btn-cancel-active-search"${cancelHiddenAttr}
            >${escapeHtml(copy.cancelLabel)}</button>
          </div>
        `;
      } else {
        statusEl.hidden = true;
        statusEl.removeAttribute('data-loading-stage');
        statusEl.removeAttribute('data-loading-kind');
        statusEl.innerHTML = '';
      }
    }

    if (container) {
      const isRefreshDim = visible && state.searchLoadingMode === 'refresh';
      container.classList.toggle('is-search-refreshing', isRefreshDim);
      if (isRefreshDim) {
        container.setAttribute('aria-hidden', 'true');
      } else {
        container.removeAttribute('aria-hidden');
      }
      if (visible && state.searchLoadingMode === 'skeleton') {
        if (!container.querySelector('.proposal-skeleton-card')) {
          container.innerHTML = buildSearchSkeletonsHtml();
        }
      }
    }
  }

  function beginSearchLoading(seq, opts) {
    const options = opts || {};
    clearSearchLoadingTimers();
    state.isSearching = true;
    state.searchLoadingKind = options.kind || 'SPECIFIC_DATES';
    state.searchLoadingMode = options.hadPreviousResults ? 'refresh' : 'skeleton';
    state.searchLoadingStage = 'initial';
    state.searchLoadingCancelVisible = false;
    state.searchLoadingVisible = !options.hadPreviousResults;

    renderSearchLoadingUi();
    syncSearchCtaUi();

    if (options.hadPreviousResults) {
      searchLoadingTimers.reveal = setTimeout(() => {
        if (seq !== latestSearchSeq || !state.isSearching) return;
        state.searchLoadingVisible = true;
        renderSearchLoadingUi();
      }, SEARCH_LOADING_REVEAL_DELAY_MS);
    }

    searchLoadingTimers.cancel = setTimeout(() => {
      if (seq !== latestSearchSeq || !state.isSearching) return;
      state.searchLoadingCancelVisible = true;
      if (state.searchLoadingVisible) {
        renderSearchLoadingUi();
      }
    }, SEARCH_LOADING_CANCEL_DELAY_MS);

    searchLoadingTimers.slow = setTimeout(() => {
      if (seq !== latestSearchSeq || !state.isSearching) return;
      state.searchLoadingStage = 'slow';
      if (state.searchLoadingVisible) {
        renderSearchLoadingUi();
      }
    }, SEARCH_LOADING_SLOW_DELAY_MS);

    searchLoadingTimers.extended = setTimeout(() => {
      if (seq !== latestSearchSeq || !state.isSearching) return;
      state.searchLoadingStage = 'extended';
      if (state.searchLoadingVisible) {
        renderSearchLoadingUi();
      }
    }, SEARCH_LOADING_EXTENDED_DELAY_MS);
  }

  function finishSearchLoading(seq) {
    if (seq !== undefined && seq !== latestSearchSeq) return;
    clearSearchLoadingTimers();
    state.isSearching = false;
    state.searchLoadingVisible = false;
    state.searchLoadingStage = 'initial';
    state.searchLoadingCancelVisible = false;
    state.inFlightSearchSnapshot = null;
    activeSearchAbortController = null;
    activeSearchCancelContext = null;
    renderSearchLoadingUi();
    syncSearchCtaUi();
  }

  function cancelActiveSearch() {
    if (!state.isSearching) return;
    const prevCtx = activeSearchCancelContext;
    const controller = activeSearchAbortController;
    latestSearchSeq += 1;
    clearSearchLoadingTimers();
    activeSearchAbortController = null;
    activeSearchCancelContext = null;
    state.isSearching = false;
    state.searchLoadingVisible = false;
    state.searchLoadingStage = 'initial';
    state.searchLoadingCancelVisible = false;
    state.inFlightSearchSnapshot = null;

    if (prevCtx) {
      state.hasExecutedSearch = prevCtx.hasExecutedSearch;
      state.lastExecutedSearchSnapshot = prevCtx.lastExecutedSearchSnapshot;
      state.validationErrorHe = prevCtx.validationErrorHe;
      state.validationErrorEn = prevCtx.validationErrorEn;
    }

    if (controller && typeof controller.abort === 'function') {
      try {
        controller.abort();
      } catch (_ignoreAbortErr) {
        // Ignore abort errors on already-settled controllers
      }
    }

    renderSearchLoadingUi();
    renderProposals();
    syncSearchDirtyState();
  }

  function syncVacationTypePills() {
    const activeSet = new Set(state.selectedVacationTypes || []);
    const isAny = activeSet.size === 0 || activeSet.has('ANY');
    document.querySelectorAll('[data-vacation-type]').forEach((btn) => {
      const vt = btn.getAttribute('data-vacation-type');
      if (vt === 'ANY') {
        btn.classList.toggle('active', isAny);
      } else {
        btn.classList.toggle('active', !isAny && activeSet.has(vt));
      }
    });
  }

  const CANONICAL_CABINS = ['ECONOMY', 'PREMIUM', 'BUSINESS'];

  function normalizeSelectedCabins(rawCabins) {
    if (!Array.isArray(rawCabins) || rawCabins.length === 0) return [];
    const validSet = new Set();
    rawCabins.forEach((raw) => {
      const c = String(raw || '').trim().toUpperCase();
      if (CANONICAL_CABINS.includes(c)) validSet.add(c);
    });
    if (validSet.size === 0 || validSet.size >= CANONICAL_CABINS.length) return [];
    return CANONICAL_CABINS.filter((c) => validSet.has(c));
  }

  function formatCabinListLabel(cabins, isHe) {
    const norm = normalizeSelectedCabins(cabins);
    return norm.map((c) => formatHandoffCabinLabel(c, isHe)).join(' + ');
  }

  function syncCabinPills() {
    const activeList = normalizeSelectedCabins(state.selectedCabins);
    const activeSet = new Set(activeList);
    const isAny = activeSet.size === 0;
    document.querySelectorAll('#cabin-filter-selector [data-cabin]').forEach((btn) => {
      const cab = String(btn.getAttribute('data-cabin') || '').trim().toUpperCase();
      if (cab === 'ANY') {
        btn.classList.toggle('active', isAny);
        btn.setAttribute('aria-pressed', isAny ? 'true' : 'false');
      } else if (CANONICAL_CABINS.includes(cab)) {
        const pressed = !isAny && activeSet.has(cab);
        btn.classList.toggle('active', pressed);
        btn.setAttribute('aria-pressed', pressed ? 'true' : 'false');
      }
    });
  }

  function applyCabinFilterForProgrammaticSearch(rawCabins) {
    state.selectedCabins = normalizeSelectedCabins(rawCabins);
    syncCabinPills();
    syncSearchFiltersSummary();
  }

  function formatVacationTypeBadge(vtype) {
    const code = String(vtype || 'ANY').toUpperCase();
    return state.locale === 'he'
      ? (VACATION_TYPE_LABELS_HE[code] || code)
      : (VACATION_TYPE_LABELS_EN[code] || code);
  }

  function getScrollBehavior() {
    if (
      typeof window !== 'undefined' &&
      window.matchMedia &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    ) {
      return 'auto';
    }
    return 'smooth';
  }

  // Selective inert targets when the shared calendar modal popup is open:
  // `#app-header` and `#mobile-thumb-dock` stay non-inert & uncovered so clicking the calendar trigger a 2nd time closes it!
  const CALENDAR_MODAL_INERT_SELECTORS = [
    '#vacation-hero',
    '#marketing-optin-banner',
    '#tuesday-deal-strip',
    '.sidebar-column',
    '#zone-results',
    '#m6-dedicated-view',
    '#site-footer'
  ];
  let calendarModalOpenerEl = null;

  const BOOKING_HANDOFF_SUPPRESS_KEY = 'fvp_elal_handoff_suppress_v1';
  const BOOKING_HANDOFF_INERT_SELECTORS = [
    '#app-header',
    '#dashboard-shell',
    '#m6-dedicated-view',
    '#site-footer',
    '#mobile-thumb-dock'
  ];
  let bookingHandoffOpenerEl = null;
  let bookingHandoffScrollbarPx = 0;
  let sharePlanOpenerEl = null;
  let sharePlanScrollbarPx = 0;
  let tuesdayDealOpenerEl = null;
  let tuesdayDealScrollbarPx = 0;
  let tuesdayPrefillPulseTimer = null;
  const KPI_TOOLTIP_HOST_SELECTOR = '.kpi-cell, .stub-weather-card, .stub-ctos-badge';
  let lastKpiPointerType = '';
  let kpiTooltipOpenedScrollY = null;

  function hasFineHoverPointer() {
    if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
      return false;
    }
    if (window.matchMedia('(hover: hover) and (pointer: fine)').matches) {
      return true;
    }
    const hasTouchPoints =
      typeof navigator !== 'undefined' && Number(navigator.maxTouchPoints || 0) > 0;
    return (
      !hasTouchPoints &&
      window.matchMedia('(pointer: none)').matches &&
      !window.matchMedia('(pointer: coarse)').matches
    );
  }

  function isTouchOnlyTooltipClick(ev) {
    if (!hasFineHoverPointer()) return true;
    const ptrType =
      (ev && typeof ev.pointerType === 'string' && ev.pointerType) ||
      lastKpiPointerType;
    return ptrType === 'touch' || ptrType === 'pen';
  }

  function syncKpiTooltipAriaExpanded(hostEl, expanded) {
    if (!hostEl) return;
    const val = expanded ? 'true' : 'false';
    if (hostEl.classList.contains('stub-ctos-badge')) {
      hostEl.setAttribute('aria-expanded', val);
    }
    const triggerBtn = hostEl.querySelector('button.kpi-info-trigger[aria-expanded]');
    if (triggerBtn) {
      triggerBtn.setAttribute('aria-expanded', val);
    }
  }

  const proposalRegistry = new Map();
  function registerProposal(key, proposal) {
    if (!key || !proposal) return;
    proposalRegistry.set(String(key), proposal);
  }
  function getProposalByKey(key) {
    return key ? (proposalRegistry.get(String(key)) || null) : null;
  }
  function clearProposalRegistryPrefix(prefix) {
    const p = String(prefix || '');
    if (!p) return;
    Array.from(proposalRegistry.keys()).forEach((k) => {
      if (k.startsWith(p)) proposalRegistry.delete(k);
    });
  }
  function resolveProposalIdentity(proposal, fallbackKey) {
    if (proposal && typeof proposal === 'object') {
      if (proposal.id !== null && proposal.id !== undefined && String(proposal.id).trim()) {
        return String(proposal.id).trim();
      }
      if (
        proposal.proposal_id !== null &&
        proposal.proposal_id !== undefined &&
        String(proposal.proposal_id).trim()
      ) {
        return String(proposal.proposal_id).trim();
      }
      const it = proposal.itinerary;
      if (it && typeof it === 'object') {
        const keyParts = [
          String(it.origin_iata || '').trim().toUpperCase(),
          String(it.destination_iata || '').trim().toUpperCase(),
          String(it.return_origin_iata || '').trim().toUpperCase(),
          String(it.departure_date || '').trim(),
          String(it.return_date || '').trim(),
          String(it.bonus_direction_coverage || '').trim().toUpperCase()
        ];
        if (keyParts.some(Boolean)) {
          return keyParts.join('|');
        }
      }
    }
    return fallbackKey ? String(fallbackKey).trim() : '';
  }
  function resolveProposalFromTrigger(el) {
    if (!el) return null;
    const directKey = el.getAttribute('data-proposal-key');
    if (directKey && proposalRegistry.has(directKey)) {
      return proposalRegistry.get(directKey);
    }
    const cardEl = typeof el.closest === 'function' ? el.closest('.proposal-card') : null;
    const cardKey = cardEl ? cardEl.getAttribute('data-proposal-key') : null;
    if (cardKey && proposalRegistry.has(cardKey)) {
      return proposalRegistry.get(cardKey);
    }
    const idxAttr =
      el.getAttribute('data-proposal-idx') ??
      (cardEl ? cardEl.getAttribute('data-proposal-idx') : null);
    if (idxAttr !== null && idxAttr !== '') {
      const idx = Number(idxAttr);
      if (Number.isInteger(idx) && idx >= 0 && Array.isArray(state.visibleRenderableProposals)) {
        return state.visibleRenderableProposals[idx] || null;
      }
    }
    const propIdAttr =
      el.getAttribute('data-proposal-id') ??
      (cardEl ? cardEl.getAttribute('data-proposal-id') : null);
    if (propIdAttr) {
      const targetId = String(propIdAttr).trim();
      for (const candidate of proposalRegistry.values()) {
        if (resolveProposalIdentity(candidate) === targetId) {
          return candidate;
        }
      }
      if (Array.isArray(state.visibleRenderableProposals)) {
        const matched = state.visibleRenderableProposals.find(
          (candidate) => resolveProposalIdentity(candidate) === targetId
        );
        if (matched) return matched;
      }
    }
    return null;
  }

  function isBookingHandoffSuppressed() {
    try {
      return (
        typeof localStorage !== 'undefined' &&
        localStorage.getItem(BOOKING_HANDOFF_SUPPRESS_KEY) === '1'
      );
    } catch (_err) {
      return false;
    }
  }

  function setBookingHandoffSuppressed(suppressed) {
    try {
      if (typeof localStorage === 'undefined') return;
      if (suppressed) {
        localStorage.setItem(BOOKING_HANDOFF_SUPPRESS_KEY, '1');
      } else {
        localStorage.removeItem(BOOKING_HANDOFF_SUPPRESS_KEY);
      }
    } catch (_err) {
      // Ignore storage access errors in restricted contexts
    }
  }

  function syncBodyScrollLock() {
    const isMobileSearchSheet = Boolean(
      state.isSearchFiltersOpen && typeof window !== 'undefined' && window.innerWidth < 1024
    );
    document.body.classList.toggle(
      'is-sheet-locked',
      Boolean(
        state.isCalendarVisible ||
          state.isProfileSheetOpen ||
          state.isBookingHandoffOpen ||
          state.isSharePlanOpen ||
          state.isTuesdayDealOpen ||
          state.isMobileMoreOpen ||
          isMobileSearchSheet
      )
    );
  }

  function syncMobileTabUi() {
    const norm = state.activeMobileTab === 'results' ? 'results' : 'search';
    const shell = document.getElementById('dashboard-shell');
    if (shell) {
      shell.setAttribute('data-mobile-tab', norm);
    }
    if (document.body) {
      document.body.setAttribute('data-mobile-tab', norm);
    }
    const isDedicated = document.body && document.body.classList.contains('m6-dedicated-active');
    const btnSearch = document.getElementById('btn-mobile-dock-search');
    const btnResults = document.getElementById('btn-mobile-dock-results');
    const btnSaved = document.getElementById('btn-mobile-dock-saved');
    const btnMore = document.getElementById('btn-mobile-dock-more');
    if (!isDedicated) {
      if (btnSearch) {
        const active = norm === 'search' && !state.isMobileMoreOpen;
        btnSearch.classList.toggle('active', active);
        if (active) btnSearch.setAttribute('aria-current', 'page');
        else btnSearch.removeAttribute('aria-current');
      }
      if (btnResults) {
        const active = norm === 'results' && !state.isMobileMoreOpen;
        btnResults.classList.toggle('active', active);
        if (active) btnResults.setAttribute('aria-current', 'page');
        else btnResults.removeAttribute('aria-current');
      }
      if (btnSaved) {
        btnSaved.classList.remove('active');
        btnSaved.removeAttribute('aria-current');
      }
      if (btnMore) {
        btnMore.classList.toggle('active', Boolean(state.isMobileMoreOpen));
      }
    }
  }

  function setMobileActiveTab(tab, opts) {
    const options = opts || {};
    const norm = tab === 'results' ? 'results' : 'search';
    state.activeMobileTab = norm;
    state.lastActiveMobileZone = norm === 'results' ? 'zone-results' : 'zone-search';
    syncMobileTabUi();
    if (
      options.scrollTop !== false &&
      typeof window !== 'undefined' &&
      window.innerWidth < 1024
    ) {
      window.scrollTo({ top: 0, behavior: getScrollBehavior() });
    }
  }

  let desktopMenuPointerDown = false;
  let desktopMenuSuppressFocusOpen = false;

  function focusDesktopMenuTriggerSilently() {
    const triggerEl = document.getElementById('btn-desktop-menu');
    if (!triggerEl || typeof triggerEl.focus !== 'function') return;
    desktopMenuSuppressFocusOpen = true;
    try {
      triggerEl.focus();
    } finally {
      desktopMenuSuppressFocusOpen = false;
    }
  }

  function setDesktopMenuMode(nextMode, opts) {
    const options = opts || {};
    const mode =
      nextMode === 'hover' || nextMode === 'pinned' || nextMode === 'keyboard'
        ? nextMode
        : 'closed';
    const willOpen = mode !== 'closed';
    const wasOpen = state.desktopMenuMode !== 'closed';
    if (willOpen && state.isAuthPopoverOpen) {
      setAuthPopoverOpen(false, { restoreFocus: false });
    }
    state.desktopMenuMode = mode;
    state.isDesktopMenuOpen = willOpen;
    const wrapEl = document.getElementById('desktop-menu-wrap');
    const triggerEl = document.getElementById('btn-desktop-menu');
    if (wrapEl) {
      wrapEl.classList.toggle('is-open', willOpen);
      if (
        !willOpen &&
        wasOpen &&
        !options.restoreFocus &&
        wrapEl.contains(document.activeElement) &&
        typeof document.activeElement.blur === 'function'
      ) {
        document.activeElement.blur();
      }
    }
    if (triggerEl) {
      triggerEl.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
      if (!willOpen && options.restoreFocus) {
        focusDesktopMenuTriggerSilently();
      }
    }
  }

  function setDesktopMenuOpen(open, opts) {
    const options = opts || {};
    setDesktopMenuMode(open ? (options.mode || 'pinned') : 'closed', options);
  }

  function setMobileMoreOpen(open, opts) {
    const options = opts || {};
    const willOpen = Boolean(open);
    if (willOpen) {
      if (state.isProfileSheetOpen) setProfileSheetOpen(false, { restoreFocus: false });
      if (state.isCalendarVisible) setCalendarVisibility(false, { restoreFocus: false });
      if (state.isSearchFiltersOpen) setSearchFiltersOpen(false);
      if (state.isAuthPopoverOpen) setAuthPopoverOpen(false, { restoreFocus: false });
      if (state.isDestPickerOpen) setDestPickerOpen(false);
    }
    state.isMobileMoreOpen = willOpen;
    const sheetEl = document.getElementById('mobile-more-sheet');
    const backdropEl = document.getElementById('mobile-more-backdrop');
    const triggerEl = document.getElementById('btn-mobile-dock-more');
    if (sheetEl) {
      if (willOpen) {
        sheetEl.removeAttribute('hidden');
        sheetEl.style.display = 'flex';
        sheetEl.classList.add('is-open');
      } else {
        sheetEl.setAttribute('hidden', '');
        sheetEl.style.display = 'none';
        sheetEl.classList.remove('is-open');
      }
    }
    if (backdropEl) {
      if (willOpen) {
        backdropEl.removeAttribute('hidden');
        backdropEl.style.display = 'block';
      } else {
        backdropEl.setAttribute('hidden', '');
        backdropEl.style.display = 'none';
      }
    }
    if (triggerEl) {
      triggerEl.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
      if (!willOpen && options.restoreFocus) {
        triggerEl.focus();
      }
    }
    syncMobileTabUi();
    syncBodyScrollLock();
  }

  function clearOpenKpiTooltips() {
    document.querySelectorAll(KPI_TOOLTIP_HOST_SELECTOR).forEach((el) => {
      el.classList.remove('is-tooltip-open');
      el.classList.remove('is-tooltip-dismissed');
      syncKpiTooltipAriaExpanded(el, false);
    });
    document.querySelectorAll('.stub-score-header.has-open-inline-kpi').forEach((hdrEl) => {
      hdrEl.classList.remove('has-open-inline-kpi');
    });
    document.querySelectorAll('.proposal-card.has-open-tooltip').forEach((cardEl) => {
      cardEl.classList.remove('has-open-tooltip');
    });
    kpiTooltipOpenedScrollY = null;
  }

  function closeAllCardMoreMenus(exceptWrap) {
    document.querySelectorAll('.card-more-wrap').forEach((wrapEl) => {
      if (exceptWrap && wrapEl === exceptWrap) return;
      wrapEl.classList.remove('is-open');
      const btnEl = wrapEl.querySelector('.btn-card-more');
      if (btnEl) {
        btnEl.setAttribute('aria-expanded', 'false');
      }
      const menuEl = wrapEl.querySelector('.card-more-menu');
      if (menuEl) {
        menuEl.hidden = true;
      }
    });
    document.querySelectorAll('.proposal-card.has-open-menu').forEach((cardEl) => {
      if (!exceptWrap || !cardEl.contains(exceptWrap)) {
        cardEl.classList.remove('has-open-menu');
      }
    });
  }

  function setCalendarVisibility(visible, optsOrScroll) {
    const options =
      optsOrScroll && typeof optsOrScroll === 'object' ? optsOrScroll : {};
    const willOpen = Boolean(visible);
    const wasOpen = Boolean(state.isCalendarVisible);

    if (willOpen && !wasOpen) {
      if (state.isBookingHandoffOpen) {
        closeBookingHandoffModal({ restoreFocus: false });
      }
      if (state.isSharePlanOpen) {
        closeSharePlanModal({ restoreFocus: false });
      }
      if (state.isTuesdayDealOpen) {
        closeTuesdayDealModal({ restoreFocus: false });
      }
      if (state.isProfileSheetOpen) {
        setProfileSheetOpen(false, { restoreFocus: false });
      }
      if (state.isAuthPopoverOpen) {
        setAuthPopoverOpen(false, { restoreFocus: false });
      }
      setDesktopMenuOpen(false);
      if (state.isMobileMoreOpen) {
        setMobileMoreOpen(false);
      }
      if (state.isSearchFiltersOpen) {
        setSearchFiltersOpen(false);
      }
      if (state.isDestPickerOpen) {
        setDestPickerOpen(false);
      }
    }

    state.isCalendarVisible = willOpen;
    const calZone = document.getElementById('zone-calendar');
    const calBackdrop = document.getElementById('calendar-modal-backdrop');
    const isHe = state.locale === 'he';

    if (calZone) {
      if (willOpen) {
        renderCalendarTable();
        renderWorkplaceCalendarTable();
        syncPlanningModeUi();
        calZone.removeAttribute('hidden');
        calZone.style.display = 'flex';
        calZone.classList.add('is-calendar-open');
        calZone.setAttribute('role', 'dialog');
        calZone.setAttribute('aria-modal', 'true');
      } else {
        calZone.setAttribute('hidden', '');
        calZone.style.display = 'none';
        calZone.classList.remove('is-calendar-open');
        calZone.removeAttribute('role');
        calZone.removeAttribute('aria-modal');
      }
    }

    if (calBackdrop) {
      if (willOpen) {
        calBackdrop.removeAttribute('hidden');
        calBackdrop.style.display = 'block';
      } else {
        calBackdrop.setAttribute('hidden', '');
        calBackdrop.style.display = 'none';
      }
    }

    CALENDAR_MODAL_INERT_SELECTORS.forEach((sel) => {
      const el = document.querySelector(sel);
      if (!el) return;
      if (willOpen) {
        el.setAttribute('inert', '');
      } else if (
        state.profileSheetView !== 'travelers' &&
        !state.isBookingHandoffOpen &&
        !state.isSharePlanOpen &&
        !state.isTuesdayDealOpen
      ) {
        el.removeAttribute('inert');
      }
    });

    syncBodyScrollLock();

    const btnTop = document.getElementById('btn-toggle-calendar');
    if (btnTop) {
      btnTop.classList.toggle('active', willOpen);
      btnTop.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
      const calLbl = document.getElementById('label-menu-calendar');
      const nextCalTxt = willOpen
        ? (isHe ? 'הסתר לוח חגים' : 'Hide Calendar')
        : (isHe ? 'לוח חגים וחופשות' : 'Calendar & Holidays');
      if (calLbl) {
        calLbl.textContent = nextCalTxt;
      } else {
        btnTop.textContent = `📅 ${nextCalTxt}`;
      }
    }
    const moreCalBtn = document.getElementById('btn-mobile-more-calendar');
    if (moreCalBtn) {
      moreCalBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    }
    const dockCalBtn = document.getElementById('btn-mobile-dock-calendar');
    if (dockCalBtn) {
      dockCalBtn.classList.toggle('active', willOpen);
      dockCalBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
      const dockLabel = dockCalBtn.querySelector('.mobile-dock-label');
      if (dockLabel) {
        dockLabel.textContent = willOpen
          ? isHe
            ? 'הסתר לוח'
            : 'Hide'
          : isHe
            ? 'חופשות'
            : 'Calendar';
      }
    }

    const dockMoreBtn = document.getElementById('btn-mobile-dock-more');
    const mobileFallbackTrigger = dockMoreBtn || dockCalBtn || btnTop;

    if (willOpen && !wasOpen) {
      const activeEl = document.activeElement;
      const fallbackTrigger =
        typeof window !== 'undefined' && window.innerWidth < 1024 ? mobileFallbackTrigger : btnTop;
      calendarModalOpenerEl =
        options.opener ||
        (activeEl && activeEl !== document.body ? activeEl : fallbackTrigger);
      if (options.focusContent !== false) {
        const closeBtn = document.getElementById('btn-close-calendar');
        if (closeBtn) {
          setTimeout(() => {
            if (!state.isCalendarVisible) return;
            closeBtn.focus();
          }, 40);
        }
      }
    } else if (!willOpen && wasOpen) {
      if (options.restoreFocus !== false) {
        const activeEl = document.activeElement;
        const focusWasInside =
          !activeEl ||
          activeEl === document.body ||
          Boolean(calZone && calZone.contains(activeEl));
        const fallbackTrigger =
          typeof window !== 'undefined' && window.innerWidth < 1024 ? mobileFallbackTrigger : btnTop;
        const openerFocusable = Boolean(
          calendarModalOpenerEl &&
            document.contains(calendarModalOpenerEl) &&
            !calendarModalOpenerEl.hasAttribute('hidden') &&
            !calendarModalOpenerEl.closest('[hidden]') &&
            calendarModalOpenerEl.offsetParent !== null
        );
        const restoreEl = openerFocusable ? calendarModalOpenerEl : fallbackTrigger;
        if (focusWasInside && restoreEl) {
          const desktopMenuWrapEl = document.getElementById('desktop-menu-wrap');
          if (desktopMenuWrapEl && desktopMenuWrapEl.contains(restoreEl)) {
            focusDesktopMenuTriggerSilently();
          } else {
            restoreEl.focus();
          }
        }
      }
      calendarModalOpenerEl = null;
    }
  }

  // Desktop (>=1180px) only: while the passenger window is open, everything else on the page is inert
  const DESKTOP_MODAL_INERT_SELECTORS = [
    '#app-header',
    '#vacation-hero',
    '#marketing-optin-banner',
    '#tuesday-deal-strip',
    '#household-summary-bar',
    '#zone-search',
    '.content-column',
    '#site-footer'
  ];
  let profileSheetOpenerEl = null;
  let authPopoverOpenerEl = null;
  // Width of the classic page scrollbar that the open passenger window is standing in for (0 = none / overlay scrollbars)
  let heldPageScrollbarPx = 0;

  function renderProfileSaveError() {
    const errEl = document.getElementById('profile-save-error');
    if (!errEl) return;
    const msg = state.locale === 'he' ? state.profileSaveErrorHe : state.profileSaveErrorEn;
    if (msg) {
      errEl.textContent = `⚠️ ${msg}`;
      errEl.removeAttribute('hidden');
    } else {
      errEl.textContent = '';
      errEl.setAttribute('hidden', '');
    }
  }

  function getActiveHeaderAuthTrigger() {
    const isAuthed = Boolean(state.auth && state.auth.authenticated && state.auth.user);
    return document.getElementById(isAuthed ? 'btn-header-account' : 'btn-header-auth');
  }

  function setAuthPopoverOpen(open, opts) {
    const options = opts || {};
    const willOpen = Boolean(open);
    const wasOpen = Boolean(state.isAuthPopoverOpen);
    if (willOpen && state.isBookingHandoffOpen) {
      closeBookingHandoffModal({ restoreFocus: false });
    }
    if (willOpen && state.isSharePlanOpen) {
      closeSharePlanModal({ restoreFocus: false });
    }
    if (willOpen && state.isTuesdayDealOpen) {
      closeTuesdayDealModal({ restoreFocus: false });
    }
    if (willOpen && state.isProfileSheetOpen) {
      setProfileSheetOpen(false, { restoreFocus: false });
    }
    if (willOpen && state.isCalendarVisible) {
      setCalendarVisibility(false, { restoreFocus: false });
    }
    if (willOpen) {
      setDesktopMenuOpen(false);
    }
    if (willOpen && state.isDestPickerOpen) {
      setDestPickerOpen(false);
    }
    state.isAuthPopoverOpen = willOpen;
    if (!willOpen && state.confirmingDeleteProfile) {
      state.confirmingDeleteProfile = false;
      renderAuthControls();
    }
    const popover = document.getElementById('header-auth-popover');
    if (popover) {
      if (willOpen) {
        popover.removeAttribute('hidden');
        popover.style.display = 'block';
      } else {
        popover.setAttribute('hidden', '');
        popover.style.display = 'none';
      }
    }
    const btnAuth = document.getElementById('btn-header-auth');
    const btnAccount = document.getElementById('btn-header-account');
    const isAuthed = Boolean(state.auth && state.auth.authenticated && state.auth.user);
    if (btnAuth) btnAuth.setAttribute('aria-expanded', willOpen && !isAuthed ? 'true' : 'false');
    if (btnAccount) btnAccount.setAttribute('aria-expanded', willOpen && isAuthed ? 'true' : 'false');

    if (willOpen) {
      if (!wasOpen) {
        const activeEl = document.activeElement;
        authPopoverOpenerEl =
          options.opener || (activeEl && activeEl !== document.body ? activeEl : getActiveHeaderAuthTrigger());
      }
      if (options.focusContent !== false) {
        const focusTarget = document.getElementById(isAuthed ? 'btn-signout' : 'btn-google-signin');
        if (focusTarget) {
          setTimeout(() => {
            if (!state.isAuthPopoverOpen) return;
            focusTarget.focus();
          }, 50);
        }
      }
    } else if (wasOpen) {
      if (options.restoreFocus !== false) {
        const activeEl = document.activeElement;
        const focusWasInside =
          !activeEl || activeEl === document.body || Boolean(popover && popover.contains(activeEl));
        const fallbackTrigger = getActiveHeaderAuthTrigger();
        const restoreEl =
          authPopoverOpenerEl && document.contains(authPopoverOpenerEl) && !authPopoverOpenerEl.hasAttribute('hidden')
            ? authPopoverOpenerEl
            : fallbackTrigger;
        if (focusWasInside && restoreEl) {
          restoreEl.focus();
        }
      }
      authPopoverOpenerEl = null;
    }
  }

  // Removes everything the desktop modal window adds (none of it is ever set below 1180px)
  function clearDesktopProfileViewState() {
    const profZone = document.getElementById('zone-profile');
    if (profZone) {
      profZone.removeAttribute('data-sheet-view');
      profZone.removeAttribute('role');
      profZone.removeAttribute('aria-modal');
      if (profZone.getAttribute('aria-labelledby') !== 'zone-profile-title') {
        profZone.setAttribute('aria-labelledby', 'zone-profile-title');
      }
    }
    DESKTOP_MODAL_INERT_SELECTORS.forEach((sel) => {
      const el = document.querySelector(sel);
      if (el) el.removeAttribute('inert');
    });
    const editBtn = document.getElementById('btn-open-profile-sheet');
    if (editBtn) editBtn.setAttribute('aria-expanded', 'false');
    document.body.style.removeProperty('padding-inline-start');
    document.body.style.removeProperty('padding-inline-end');
    state.profileSheetView = null;
    if (state.profileSaveErrorHe || state.profileSaveErrorEn) {
      state.profileSaveErrorHe = null;
      state.profileSaveErrorEn = null;
      renderProfileSaveError();
    }
  }

  // A sheet opened below 1180px must not survive at desktop width, and a desktop modal window must not survive below it
  function closeProfileSheetOnBreakpointCross() {
    if (typeof window === 'undefined') return;
    if ((state.isCalendarVisible || state.isBookingHandoffOpen || state.isSharePlanOpen || state.isTuesdayDealOpen) && !state.isProfileSheetOpen) return;
    if (!state.isProfileSheetOpen && !document.body.classList.contains('is-sheet-locked')) return;
    const isSheetViewport = window.innerWidth < 1180;
    const openedAsDesktopView = state.profileSheetView !== null;
    if (isSheetViewport === openedAsDesktopView) {
      setProfileSheetOpen(false);
    }
  }

  function setProfileSheetOpen(open, opts) {
    const options = opts || {};
    const willOpen = Boolean(open);
    if (willOpen && state.isBookingHandoffOpen) {
      closeBookingHandoffModal({ restoreFocus: false });
    }
    if (willOpen && state.isSharePlanOpen) {
      closeSharePlanModal({ restoreFocus: false });
    }
    if (willOpen && state.isTuesdayDealOpen) {
      closeTuesdayDealModal({ restoreFocus: false });
    }
    if (willOpen && state.isAuthPopoverOpen) {
      setAuthPopoverOpen(false, { restoreFocus: false });
    }
    if (willOpen) {
      setDesktopMenuOpen(false);
    }
    if (willOpen && state.isMobileMoreOpen) {
      setMobileMoreOpen(false);
    }
    if (willOpen && state.isSearchFiltersOpen) {
      setSearchFiltersOpen(false);
    }
    if (willOpen && state.isCalendarVisible) {
      setCalendarVisibility(false, { restoreFocus: false });
    }
    const isSheetViewport = typeof window !== 'undefined' && window.innerWidth < 1180;
    const profZone = document.getElementById('zone-profile');
    const backdrop = document.getElementById('profile-sheet-backdrop');
    const btnEditTravelers = document.getElementById('btn-open-profile-sheet');
    const dockProfBtn = document.querySelector('.mobile-dock-btn[data-dock-zone="zone-profile"]');

    if (!isSheetViewport) {
      // Desktop (>=1180px): clicking "Edit" opens the travelers panel as a wide centered modal dialog
      const view = willOpen ? 'travelers' : null;
      const wasOpen = state.isProfileSheetOpen;
      const isModal = view === 'travelers';
      const pageScrollbarPx = document.body.classList.contains('is-sheet-locked')
        ? heldPageScrollbarPx
        : Math.max(0, window.innerWidth - document.documentElement.clientWidth);
      clearDesktopProfileViewState();
      state.isProfileSheetOpen = Boolean(view);
      state.profileSheetView = view;
      if (profZone) {
        profZone.classList.toggle('is-sheet-open', Boolean(view));
        if (view) {
          profZone.setAttribute('data-sheet-view', view);
          profZone.setAttribute('role', 'dialog');
          profZone.setAttribute('aria-modal', 'true');
        }
      }
      if (backdrop) {
        if (isModal) {
          backdrop.removeAttribute('hidden');
          backdrop.style.display = 'block';
        } else {
          backdrop.setAttribute('hidden', '');
          backdrop.style.display = 'none';
        }
      }
      if (isModal) {
        DESKTOP_MODAL_INERT_SELECTORS.forEach((sel) => {
          const el = document.querySelector(sel);
          if (el) el.setAttribute('inert', '');
        });
      }
      syncBodyScrollLock();
      heldPageScrollbarPx = isModal ? pageScrollbarPx : 0;
      if (heldPageScrollbarPx > 0) {
        const scrollbarSide =
          getComputedStyle(document.documentElement).direction === 'rtl'
            ? 'padding-inline-start'
            : 'padding-inline-end';
        document.body.style.setProperty(scrollbarSide, `${heldPageScrollbarPx}px`);
      }
      if (btnEditTravelers) btnEditTravelers.setAttribute('aria-expanded', isModal ? 'true' : 'false');
      if (dockProfBtn) dockProfBtn.classList.remove('active');
      if (isModal) {
        if (!wasOpen) {
          const activeEl = document.activeElement;
          profileSheetOpenerEl =
            options.opener || (activeEl && activeEl !== document.body ? activeEl : btnEditTravelers);
        }
        const flycardFocusTarget =
          options.focusFlycard &&
          (document.querySelector('#profile-flycard-toggle .profile-flycard-opt[data-flycard-choice="true"]') ||
            document.getElementById('btn-profile-gmail-unlock'));
        const matmidFocusTarget =
          options.focusMatmid &&
          (() => {
            const el = document.getElementById('prof-matmid-points');
            return el && !el.disabled ? el : document.getElementById('btn-profile-gmail-unlock');
          })();
        const focusTarget =
          flycardFocusTarget ||
          matmidFocusTarget ||
          document.querySelector('#zone-profile .btn-stepper-adults-plus') ||
          document.getElementById('btn-apply-profile-sheet');
        if (focusTarget) {
          setTimeout(() => {
            if (state.profileSheetView !== 'travelers') return;
            focusTarget.focus();
            if (options.focusMatmid && typeof focusTarget.select === 'function') {
              focusTarget.select();
            }
          }, 80);
        }
      } else if (wasOpen) {
        if (options.restoreFocus !== false) {
          const activeEl = document.activeElement;
          const focusWasInside =
            !activeEl || activeEl === document.body || Boolean(profZone && profZone.contains(activeEl));
          if (focusWasInside && profileSheetOpenerEl && document.contains(profileSheetOpenerEl)) {
            profileSheetOpenerEl.focus();
          }
        }
        profileSheetOpenerEl = null;
      }
      return;
    }

    const wasSheetOpen = state.isProfileSheetOpen;
    clearDesktopProfileViewState();
    state.isProfileSheetOpen = willOpen;
    if (!willOpen && (state.profileSaveErrorHe || state.profileSaveErrorEn)) {
      state.profileSaveErrorHe = null;
      state.profileSaveErrorEn = null;
      renderProfileSaveError();
    }
    if (profZone) {
      profZone.classList.toggle('is-sheet-open', state.isProfileSheetOpen);
    }
    if (backdrop) {
      if (state.isProfileSheetOpen) {
        backdrop.removeAttribute('hidden');
        backdrop.style.display = 'block';
      } else {
        backdrop.setAttribute('hidden', '');
        backdrop.style.display = 'none';
      }
    }
    syncBodyScrollLock();
    if (btnEditTravelers) {
      btnEditTravelers.setAttribute('aria-expanded', state.isProfileSheetOpen ? 'true' : 'false');
    }
    if (dockProfBtn) {
      if (state.isProfileSheetOpen) {
        document.querySelectorAll('.mobile-dock-btn').forEach((b) => {
          const z = b.getAttribute('data-dock-zone');
          if (z !== 'zone-calendar' && z !== 'zone-profile') {
            if (b.classList.contains('active')) {
              state.lastActiveMobileZone = z;
            }
            b.classList.remove('active');
          }
        });
        dockProfBtn.classList.add('active');
      } else {
        dockProfBtn.classList.remove('active');
        const restoreZone = state.lastActiveMobileZone || 'zone-search';
        const restoreBtn = document.querySelector(`.mobile-dock-btn[data-dock-zone="${restoreZone}"]`);
        if (restoreBtn) {
          restoreBtn.classList.add('active');
        }
      }
    }
    if (state.isProfileSheetOpen) {
      if (!wasSheetOpen) {
        const activeEl = document.activeElement;
        profileSheetOpenerEl =
          options.opener || (activeEl && activeEl !== document.body ? activeEl : btnEditTravelers);
      }
      if (options.focusFlycard || options.focusMatmid) {
        const focusEl =
          (options.focusFlycard &&
            (document.querySelector('#profile-flycard-toggle .profile-flycard-opt[data-flycard-choice="true"]') ||
              document.getElementById('btn-profile-gmail-unlock'))) ||
          (options.focusMatmid &&
            (() => {
              const el = document.getElementById('prof-matmid-points');
              return el && !el.disabled ? el : document.getElementById('btn-profile-gmail-unlock');
            })()) ||
          document.querySelector('#zone-profile .btn-stepper-adults-plus') ||
          document.getElementById('btn-apply-profile-sheet');
        if (focusEl) {
          setTimeout(() => {
            if (!state.isProfileSheetOpen) return;
            focusEl.focus();
            if (options.focusMatmid && typeof focusEl.select === 'function') focusEl.select();
          }, 90);
        }
      }
    } else if (wasSheetOpen) {
      if (options.restoreFocus !== false) {
        const activeEl = document.activeElement;
        const focusWasInside =
          !activeEl || activeEl === document.body || Boolean(profZone && profZone.contains(activeEl));
        if (focusWasInside && profileSheetOpenerEl && document.contains(profileSheetOpenerEl)) {
          profileSheetOpenerEl.focus();
        }
      }
      profileSheetOpenerEl = null;
    }
  }

  function isOneWaySearchMode() {
    return (
      state.searchDirection === 'OUTBOUND_ONLY' ||
      state.searchDirection === 'INBOUND_ONLY'
    );
  }

  function getUiDateMode() {
    return isOneWaySearchMode() ? 'ONE_WAY_SEARCH' : state.dateSelectionMode;
  }

  function normalizeOneWayFlexDays(val) {
    const n = Number(val);
    if (ONE_WAY_FLEX_OPTIONS.includes(n)) return n;
    return DEFAULT_ONE_WAY_FLEX_DAYS;
  }

  function computeOneWayWindowFromTarget(targetIso, flexDays) {
    const todayIso = drpGetTodayIso();
    const safeTarget = drpIsIso(targetIso)
      ? (targetIso < todayIso ? todayIso : targetIso)
      : addDaysIso(todayIso, 21);
    const flex = normalizeOneWayFlexDays(flexDays);
    let startIso = flex > 0 ? addDaysIso(safeTarget, -flex) : safeTarget;
    if (!drpIsIso(startIso) || startIso < todayIso) {
      startIso = todayIso;
    }
    let endIso = flex > 0 ? addDaysIso(safeTarget, flex) : safeTarget;
    if (!drpIsIso(endIso) || endIso < startIso) {
      endIso = startIso;
    }
    return { target: safeTarget, flex, dep: startIso, ret: endIso };
  }

  function syncOneWayFlexButtons() {
    const activeFlex = normalizeOneWayFlexDays(state.oneWayFlexDays);
    document.querySelectorAll('#ow-flex-pills .ow-flex-pill').forEach((btn) => {
      const f = Number(btn.getAttribute('data-ow-flex'));
      const isActive = f === activeFlex;
      btn.classList.toggle('active', isActive);
      btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
    });
  }

  function applyOneWayTargetAndFlex(targetIso, flexDays, opts) {
    const options = opts || {};
    const computed = computeOneWayWindowFromTarget(targetIso, flexDays);
    state.oneWayTargetDate = computed.target;
    state.oneWayFlexDays = computed.flex;
    state.savedOneWayDates = {
      target: computed.target,
      flex: computed.flex,
      dep: computed.dep,
      ret: computed.ret
    };
    const depEl = document.getElementById('input-dep-date');
    const retEl = document.getElementById('input-ret-date');
    if (options.markEdited) {
      state.userEditedManualDates = true;
    }
    if (depEl) depEl.value = computed.dep;
    if (retEl) retEl.value = computed.ret;
    if (options.fireEvents) {
      if (depEl) {
        depEl.dispatchEvent(new Event('input', { bubbles: true }));
        depEl.dispatchEvent(new Event('change', { bubbles: true }));
      }
      if (retEl) {
        retEl.dispatchEvent(new Event('input', { bubbles: true }));
        retEl.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }
    syncOneWayFlexButtons();
    syncDateRangeTriggers();
    persistOneWayUiState();
    return computed;
  }

  function persistOneWayUiState() {
    try {
      if (typeof sessionStorage === 'undefined') return;
      if (!isOneWaySearchMode()) {
        sessionStorage.removeItem(ONE_WAY_UI_STATE_KEY);
        return;
      }
      const depEl = document.getElementById('input-dep-date');
      const retEl = document.getElementById('input-ret-date');
      const dep = (depEl && depEl.value) || (state.savedOneWayDates && state.savedOneWayDates.dep) || '';
      let ret = (retEl && retEl.value) || (state.savedOneWayDates && state.savedOneWayDates.ret) || dep;
      if (drpIsIso(dep)) {
        if (!drpIsIso(ret) || ret < dep) {
          ret = dep;
        } else if (drpDiffDays(dep, ret) + 1 > MAX_ONE_WAY_WINDOW_DAYS) {
          ret = addDaysIso(dep, MAX_ONE_WAY_WINDOW_DAYS - 1);
        }
      }
      const flex = normalizeOneWayFlexDays(state.oneWayFlexDays);
      const target =
        (drpIsIso(state.oneWayTargetDate) && state.oneWayTargetDate) ||
        (state.savedOneWayDates && drpIsIso(state.savedOneWayDates.target) && state.savedOneWayDates.target) ||
        dep;
      sessionStorage.setItem(
        ONE_WAY_UI_STATE_KEY,
        JSON.stringify({
          mode: 'ONE_WAY_SEARCH',
          direction: state.searchDirection,
          target,
          flex,
          dep,
          ret
        })
      );
    } catch (_e) {
      // Ignore storage errors in restricted environments
    }
  }

  function restoreOneWayUiStateFromSession() {
    try {
      if (typeof sessionStorage === 'undefined') return null;
      const raw = sessionStorage.getItem(ONE_WAY_UI_STATE_KEY);
      if (!raw) return null;
      const parsed = JSON.parse(raw);
      if (!parsed || parsed.mode !== 'ONE_WAY_SEARCH') return null;
      const dir =
        parsed.direction === 'INBOUND_ONLY' ? 'INBOUND_ONLY' : 'OUTBOUND_ONLY';
      const dep = drpIsIso(parsed.dep) ? parsed.dep : '';
      let ret = drpIsIso(parsed.ret) ? parsed.ret : dep;
      if (dep && ret && ret < dep) ret = dep;
      if (dep && ret && drpDiffDays(dep, ret) + 1 > MAX_ONE_WAY_WINDOW_DAYS) {
        ret = addDaysIso(dep, MAX_ONE_WAY_WINDOW_DAYS - 1);
      }
      const hasExplicitFlex =
        parsed.flex !== undefined && parsed.flex !== null && ONE_WAY_FLEX_OPTIONS.includes(Number(parsed.flex));
      const flex = hasExplicitFlex
        ? Number(parsed.flex)
        : (dep && ret && dep === ret ? 0 : DEFAULT_ONE_WAY_FLEX_DAYS);
      const target = drpIsIso(parsed.target)
        ? parsed.target
        : (dep && ret ? addDaysIso(dep, Math.floor(drpDiffDays(dep, ret) / 2)) : dep);
      return { direction: dir, target, flex, dep, ret };
    } catch (_e) {
      return null;
    }
  }

  function computeDefaultOneWayWindow(direction, rtDep, rtRet) {
    const todayIso = drpGetTodayIso();
    const anchor =
      direction === 'INBOUND_ONLY'
        ? (drpIsIso(rtRet) ? rtRet : (drpIsIso(rtDep) ? rtDep : addDaysIso(todayIso, 21)))
        : (drpIsIso(rtDep) ? rtDep : addDaysIso(todayIso, 21));
    return computeOneWayWindowFromTarget(anchor, state.oneWayFlexDays);
  }

  function syncOneWayDirectionButtons() {
    document.querySelectorAll('#controls-one-way-direction .ow-dir-btn').forEach((btn) => {
      const dir = btn.getAttribute('data-ow-direction');
      const isActive = dir === state.searchDirection;
      btn.classList.toggle('active', isActive);
      btn.setAttribute('aria-pressed', isActive ? 'true' : 'false');
    });
    syncSearchDirtyState();
  }

  function getActiveSearchFiltersCount() {
    if (isOneWaySearchMode()) {
      return normalizeSelectedCabins(state.selectedCabins).length > 0 ? 1 : 0;
    }
    let count = 0;
    if (normalizeSelectedCabins(state.selectedCabins).length > 0) count += 1;
    const activeStyles = (state.selectedVacationTypes || []).filter((vt) => vt && vt !== 'ANY');
    if (activeStyles.length > 0) count += 1;
    const isWp = isWorkplaceModeProfile(state.profile);
    if (
      isWp &&
      state.maxWorkdaysOffBudget !== null &&
      Number.isFinite(state.maxWorkdaysOffBudget)
    ) {
      count += 1;
    }
    if (state.dateSelectionMode === 'SPECIFIC_DATES') {
      if (state.dateWindowMode !== 'FLEXIBLE_RANGE') {
        const flexEl = document.getElementById('input-flex-days');
        const flexVal = flexEl ? Number(flexEl.value) : 2;
        if (Number.isFinite(flexVal) && flexVal !== 2) count += 1;
      }
    } else if (state.smartPreset !== 'WEEKEND_GETAWAY' && (state.userEditedMinNights || state.userEditedMaxNights)) {
      count += 1;
    }
    return count;
  }

  function syncDatesFlexHelperLine() {
    const lineEl = document.getElementById('dates-flex-helper-line');
    if (!lineEl) return;
    const isHe = state.locale === 'he';
    const flexEl = document.getElementById('input-flex-days');
    const flexVal = flexEl ? Number(flexEl.value) : 2;
    const clamped = Number.isFinite(flexVal) ? Math.max(0, Math.min(7, flexVal)) : 2;
    if (clamped === 0) {
      lineEl.textContent = isHe
        ? 'תאריכים מדויקים (ניתן להוסיף גמישות בסינון נוסף)'
        : 'Exact dates (adjust flexibility in More Filters)';
    } else {
      lineEl.textContent = isHe
        ? `כולל גמישות של ±${clamped} ימים (ניתן לשנות בסינון נוסף)`
        : `Includes ±${clamped} days flexibility (adjustable in More Filters)`;
    }
  }

  function syncDateFlexPresetsUi() {
    const flexEl = document.getElementById('input-flex-days');
    const flexStr = flexEl ? String(flexEl.value) : '2';
    document.querySelectorAll('#date-flex-presets [data-flex-preset]').forEach((btn) => {
      const isMatch = btn.getAttribute('data-flex-preset') === flexStr;
      btn.classList.toggle('active', isMatch);
      btn.setAttribute('aria-pressed', isMatch ? 'true' : 'false');
    });
    syncDatesFlexHelperLine();
  }

  function syncDurationPresetsUi() {
    const minEl = document.getElementById('input-min-nights');
    const maxEl = document.getElementById('input-max-nights');
    const minN = minEl ? Number(minEl.value || 4) : 4;
    const maxN = maxEl ? Number(maxEl.value || 7) : 7;
    let activeKey = '';
    if (maxN <= 4) activeKey = 'SHORT';
    else if (minN >= 8) activeKey = 'LONG';
    else if (minN >= 4 && maxN <= 7) activeKey = 'WEEK';
    document.querySelectorAll('#duration-presets [data-duration-preset]').forEach((btn) => {
      const isMatch = btn.getAttribute('data-duration-preset') === activeKey;
      btn.classList.toggle('active', isMatch);
      btn.setAttribute('aria-pressed', isMatch ? 'true' : 'false');
    });
  }

  function setSearchFiltersOpen(open, opts) {
    const options = opts || {};
    const willOpen = Boolean(open);
    const wasOpen = Boolean(state.isSearchFiltersOpen);
    const activeElBeforeClose = !willOpen ? document.activeElement : null;
    if (willOpen) {
      if (state.isProfileSheetOpen) setProfileSheetOpen(false, { restoreFocus: false });
      if (state.isCalendarVisible) setCalendarVisibility(false, { restoreFocus: false });
      setDesktopMenuOpen(false);
      if (state.isMobileMoreOpen) setMobileMoreOpen(false);
      if (state.isDestPickerOpen) setDestPickerOpen(false);
    }
    state.isSearchFiltersOpen = willOpen;
    const isMobileSheet = Boolean(willOpen && typeof window !== 'undefined' && window.innerWidth < 1024);
    state.searchFiltersOpenedAsDesktop = willOpen
      ? typeof window !== 'undefined' && window.innerWidth >= 1024
      : null;
    const drawerEl = document.getElementById('search-secondary-drawer');
    const toggleBtn = document.getElementById('btn-toggle-search-filters');
    const backdropEl = document.getElementById('search-filters-backdrop');
    const focusWasInsideBeforeClose =
      !activeElBeforeClose ||
      activeElBeforeClose === document.body ||
      Boolean(drawerEl && drawerEl.contains(activeElBeforeClose));
    if (drawerEl) {
      drawerEl.classList.toggle('is-open', willOpen);
      if (willOpen) {
        drawerEl.removeAttribute('hidden');
        if (isMobileSheet) {
          drawerEl.setAttribute('role', 'dialog');
          drawerEl.setAttribute('aria-modal', 'true');
        } else {
          drawerEl.removeAttribute('role');
          drawerEl.removeAttribute('aria-modal');
        }
      } else {
        drawerEl.setAttribute('hidden', '');
        drawerEl.removeAttribute('role');
        drawerEl.removeAttribute('aria-modal');
      }
    }
    if (toggleBtn) {
      toggleBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    }
    if (backdropEl) {
      const showBackdrop = isMobileSheet;
      if (showBackdrop) {
        backdropEl.removeAttribute('hidden');
        backdropEl.style.display = 'block';
      } else {
        backdropEl.setAttribute('hidden', '');
        backdropEl.style.display = 'none';
      }
    }
    syncBodyScrollLock();
    syncSearchFiltersSummary();
    if (!willOpen && wasOpen && options.restoreFocus && toggleBtn) {
      if (
        focusWasInsideBeforeClose &&
        document.contains(toggleBtn) &&
        !toggleBtn.closest('[hidden]')
      ) {
        toggleBtn.focus();
      }
    }
  }

  // A filters sheet opened below 1024px must not survive at desktop width, and an inline desktop drawer must not morph into a modal sheet below 1024px
  function closeSearchFiltersOnBreakpointCross() {
    if (typeof window === 'undefined' || !state.isSearchFiltersOpen) return;
    const nowDesktop = window.innerWidth >= 1024;
    if (
      state.searchFiltersOpenedAsDesktop !== null &&
      nowDesktop !== state.searchFiltersOpenedAsDesktop
    ) {
      setSearchFiltersOpen(false);
    }
  }

  function syncSearchFiltersSummary() {
    const isHe = state.locale === 'he';
    const summaryEl = document.getElementById('search-filters-summary-text');
    const badgeEl = document.getElementById('search-filters-active-badge');
    const toggleBtn = document.getElementById('btn-toggle-search-filters');
    const drawerEl = document.getElementById('search-secondary-drawer');
    if (drawerEl) {
      drawerEl.classList.toggle('is-open', Boolean(state.isSearchFiltersOpen));
      if (state.isSearchFiltersOpen) drawerEl.removeAttribute('hidden');
      else drawerEl.setAttribute('hidden', '');
    }
    if (toggleBtn) {
      toggleBtn.setAttribute('aria-expanded', state.isSearchFiltersOpen ? 'true' : 'false');
    }
    if (summaryEl) {
      const activeCabins = normalizeSelectedCabins(state.selectedCabins);
      if (activeCabins.length > 0) {
        const cabLabel = formatCabinListLabel(activeCabins, isHe);
        summaryEl.textContent = isHe
          ? `⚙️ סינון נוסף · ${cabLabel}`
          : `⚙️ More Filters · ${cabLabel}`;
      } else {
        summaryEl.textContent = isHe
          ? '⚙️ סינון נוסף (אופציונלי)'
          : '⚙️ More Filters (Optional)';
      }
    }
    if (badgeEl) {
      const cnt = getActiveSearchFiltersCount();
      badgeEl.textContent = String(cnt);
      if (cnt > 0) badgeEl.removeAttribute('hidden');
      else badgeEl.setAttribute('hidden', '');
    }
    syncSearchDirtyState();
  }

  function buildSearchCriteriaSnapshot() {
    const uiMode = getUiDateMode();
    const isOw = uiMode === 'ONE_WAY_SEARCH';
    const destCodes = getSelectedDestinationCodes().slice().sort();
    const depVal = (document.getElementById('input-dep-date') || {}).value || '';
    const retVal = (document.getElementById('input-ret-date') || {}).value || '';
    const selectHolidayEl = document.getElementById('select-direct-holiday');
    const holidayVal = (selectHolidayEl && selectHolidayEl.value) || 'BEST_YEAR_MAXIMIZER';
    const selectedHolidayOpt =
      selectHolidayEl && selectHolidayEl.selectedOptions && selectHolidayEl.selectedOptions[0];
    const holidayYear =
      selectedHolidayOpt && selectedHolidayOpt.dataset && selectedHolidayOpt.dataset.year
        ? Number(selectedHolidayOpt.dataset.year)
        : null;
    const flexRaw = (document.getElementById('input-flex-days') || {}).value;
    const flexVal = flexRaw === '' || flexRaw === undefined ? 2 : Number(flexRaw);
    const minNights = Number((document.getElementById('input-min-nights') || {}).value || 4);
    const maxNights = Number((document.getElementById('input-max-nights') || {}).value || 7);
    const bridgeDays = Number((document.getElementById('input-bridge-days') || {}).value || 3);
    const cabins = normalizeSelectedCabins(state.selectedCabins);
    const vacTypes = isOw
      ? []
      : Array.from(new Set(state.selectedVacationTypes || []))
          .filter((v) => v && v !== 'ANY')
          .sort();
    const children = ((state.profile && state.profile.children) || []).map((ch) => ({
      age: Number(ch.child_age_years ?? 6),
      fw: ch.framework_type || null,
      swd: Number(ch.school_week_days || 5),
      ext: ch.holiday_extension_mode || 'NITZANIM_FULL_WITH_JULY',
      camp: ch.treat_camp_as_vacation !== false
    }));
    const adults = Number((state.profile && state.profile.adults_count) || 2);
    const maxWorkdays =
      !isOw &&
      children.length === 0 &&
      state.maxWorkdaysOffBudget !== null &&
      Number.isFinite(state.maxWorkdaysOffBudget)
        ? Number(state.maxWorkdaysOffBudget)
        : null;

    const isFlexMode = uiMode === 'SPECIFIC_DATES' && state.dateWindowMode === 'FLEXIBLE_RANGE';
    const smartPresetVal = uiMode === 'HOLIDAY_DIRECT_INTENT' ? (state.smartPreset || 'BEST_YEAR_MAXIMIZER') : null;
    const isWeekendPreset = smartPresetVal === 'WEEKEND_GETAWAY';
    const effectiveHolVal =
      uiMode !== 'HOLIDAY_DIRECT_INTENT'
        ? ''
        : (isWeekendPreset
            ? 'WEEKEND_GETAWAY'
            : (smartPresetVal === 'BEST_YEAR_MAXIMIZER' ? 'BEST_YEAR_MAXIMIZER' : holidayVal));

    return JSON.stringify({
      uiMode,
      dir: isOw ? (state.searchDirection || 'OUTBOUND_ONLY') : 'ROUND_TRIP',
      dwMode: uiMode === 'SPECIFIC_DATES' ? (state.dateWindowMode || 'EXACT') : null,
      flexStart: isFlexMode ? (state.flexWindowStart || '') : '',
      flexEnd: isFlexMode ? (state.flexWindowEnd || '') : '',
      flexMinN: isFlexMode ? Number(state.flexMinNights || 6) : null,
      flexMaxN: isFlexMode ? Number(state.flexMaxNights || 8) : null,
      smartPreset: smartPresetVal,
      weekendFlex: isWeekendPreset ? Number(state.weekendFlexDays ?? 1) : null,
      weekendTf: isWeekendPreset ? (state.weekendTimeframe || null) : null,
      dests: destCodes,
      dep: (uiMode === 'HOLIDAY_DIRECT_INTENT' || isFlexMode) ? '' : depVal,
      ret: (uiMode === 'HOLIDAY_DIRECT_INTENT' || isFlexMode) ? '' : retVal,
      owFlex: isOw ? normalizeOneWayFlexDays(state.oneWayFlexDays) : null,
      hol: effectiveHolVal,
      holYr: uiMode === 'HOLIDAY_DIRECT_INTENT' && !isWeekendPreset && effectiveHolVal !== 'BEST_YEAR_MAXIMIZER' ? holidayYear : null,
      flex: uiMode === 'SPECIFIC_DATES' && !isFlexMode ? flexVal : null,
      minN: uiMode === 'HOLIDAY_DIRECT_INTENT' && !isWeekendPreset ? minNights : null,
      maxN: uiMode === 'HOLIDAY_DIRECT_INTENT' && !isWeekendPreset ? maxNights : null,
      brg: uiMode === 'HOLIDAY_DIRECT_INTENT' ? bridgeDays : null,
      cab: cabins,
      vt: vacTypes,
      wd: maxWorkdays,
      ad: adults,
      ch: children,
      sortBy: state.sortBy || 'RECOMMENDED',
      ignoreBudget: Boolean(state.ignorePointsBudget),
      fc: Boolean(state.auth && state.auth.authenticated && state.profile && state.profile.has_flycard),
      pts:
        state.auth && state.auth.authenticated
          ? Math.max(0, Math.round(Number((state.profile && state.profile.matmid_points_balance) || 0)))
          : 0
    });
  }

  function syncSearchCtaUi() {
    const btn = document.getElementById('btn-run-search');
    if (!btn) return;
    const isHe = state.locale === 'he';
    if (state.isSearchDirty) {
      btn.classList.remove('is-searching');
      btn.setAttribute('data-searching', 'false');
      btn.removeAttribute('aria-busy');
      btn.classList.add('is-search-dirty');
      btn.setAttribute('data-search-dirty', 'true');
      btn.textContent = isHe ? 'עדכן תוצאות' : 'Update Results';
      btn.setAttribute(
        'aria-label',
        isHe
          ? 'עדכן תוצאות — קיימים שינויים שטרם הוחלו'
          : 'Update Results — unsaved filter changes'
      );
    } else if (state.isSearching) {
      btn.classList.remove('is-search-dirty');
      btn.setAttribute('data-search-dirty', 'false');
      btn.classList.add('is-searching');
      btn.setAttribute('data-searching', 'true');
      btn.setAttribute('aria-busy', 'true');
      btn.textContent = isHe ? 'מחפש...' : 'Searching...';
      btn.removeAttribute('aria-label');
    } else {
      btn.classList.remove('is-search-dirty');
      btn.setAttribute('data-search-dirty', 'false');
      btn.classList.remove('is-searching');
      btn.setAttribute('data-searching', 'false');
      btn.removeAttribute('aria-busy');
      btn.textContent = isOneWaySearchMode()
        ? (isHe ? '✈️ מצא טיסות בונוס' : '✈️ Find Bonus Flights')
        : (isHe ? '✈️ מצא לי חופשות' : '✈️ Find My Vacations');
      btn.removeAttribute('aria-label');
    }
  }

  function syncSearchDirtyState() {
    const nextDirty = Boolean(
      state.hasExecutedSearch &&
        state.lastExecutedSearchSnapshot !== null &&
        buildSearchCriteriaSnapshot() !== state.lastExecutedSearchSnapshot
    );
    state.isSearchDirty = nextDirty;
    syncSearchCtaUi();
  }

  function getSelectedDestinationCodes() {
    if (Array.isArray(state.selectedDestinations) && state.selectedDestinations.length > 0) {
      return state.selectedDestinations.slice();
    }
    return ['ANYWHERE'];
  }

  function syncNativeSelectFromDestState() {
    const selectEl = document.getElementById('select-destination');
    if (!selectEl || !selectEl.options) return;
    const activeSet = new Set(state.selectedDestinations || []);
    const isAnywhere = activeSet.size === 0;
    Array.from(selectEl.options).forEach((opt) => {
      const code = String(opt.value || '').trim().toUpperCase();
      if (code === 'ANYWHERE') {
        opt.selected = isAnywhere;
      } else {
        opt.selected = !isAnywhere && activeSet.has(code);
      }
    });
  }

  function syncDestStateFromNativeSelect() {
    const selectEl = document.getElementById('select-destination');
    if (!selectEl || !selectEl.options) return;
    const chosen = Array.from(selectEl.selectedOptions || [])
      .map((opt) => String(opt.value || '').trim().toUpperCase())
      .filter(Boolean);
    if (
      chosen.length === 0 ||
      (chosen.length === 1 && (chosen[0] === 'ANYWHERE' || chosen[0] === 'ALL'))
    ) {
      state.selectedDestinations = [];
    } else {
      const specific = chosen.filter((c) => c !== 'ANYWHERE' && c !== 'ALL');
      state.selectedDestinations = Array.from(new Set(specific));
    }
    syncNativeSelectFromDestState();
  }

  function formatDestOptionCleanLabel(optEl, isHe) {
    if (!optEl) return '';
    const code = String(optEl.value || '').trim().toUpperCase();
    if (code === 'ANYWHERE') {
      return isHe ? '🌍 כל היעדים הפתוחים' : '🌍 All Open Destinations';
    }
    const rawLabel = String(
      (isHe ? optEl.getAttribute('data-he') : optEl.getAttribute('data-en')) ||
        optEl.textContent ||
        code
    ).trim();
    return rawLabel
      .replace(/\s*\([A-Z]{3}(?:\s*\/\s*[A-Z]{3})*\)\s*$/, '')
      .replace(/\s*\(ANYWHERE\)\s*$/i, '')
      .trim() || code;
  }

  function formatDestOptionShortName(optEl, isHe) {
    if (!optEl) return '';
    const clean = formatDestOptionCleanLabel(optEl, isHe);
    const primaryCity = clean.split(',')[0].trim();
    return primaryCity || clean;
  }

  const CARD_WEEKDAYS_HE = ['א׳', 'ב׳', 'ג׳', 'ד׳', 'ה׳', 'ו׳', 'שבת'];
  const CARD_WEEKDAYS_FULL_HE = [
    'יום ראשון',
    'יום שני',
    'יום שלישי',
    'יום רביעי',
    'יום חמישי',
    'יום שישי',
    'שבת'
  ];
  const CARD_WEEKDAYS_EN = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];
  const CARD_WEEKDAYS_FULL_EN = [
    'Sunday',
    'Monday',
    'Tuesday',
    'Wednesday',
    'Thursday',
    'Friday',
    'Saturday'
  ];
  const FULL_MONTHS_EN = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December'
  ];

  function formatCardShortDate(isoStr, isHe) {
    const p = parseIsoParts(isoStr);
    if (!p) return String(isoStr || '').trim();
    if (isHe) {
      return `${p.d} ${SHORT_MONTHS_HE_WITH_BET[p.m - 1] || SHORT_MONTHS_HE[p.m - 1] || p.m}`;
    }
    return `${SHORT_MONTHS_EN[p.m - 1] || p.m} ${p.d}`;
  }

  function formatCardDateWithWeekdayParts(isoStr, isHe) {
    const p = parseIsoParts(isoStr);
    const dateShort = formatCardShortDate(isoStr, isHe);
    if (!p) {
      return { weekdayShort: '', dateShort, fullAria: dateShort };
    }
    const dow = new Date(Date.UTC(p.y, p.m - 1, p.d)).getUTCDay();
    if (isHe) {
      const wdShort = CARD_WEEKDAYS_HE[dow] || '';
      const wdFull = CARD_WEEKDAYS_FULL_HE[dow] || wdShort;
      const monFull = FULL_MONTHS_HE_WITH_BET[p.m - 1] || SHORT_MONTHS_HE_WITH_BET[p.m - 1] || String(p.m);
      return {
        weekdayShort: wdShort,
        dateShort,
        fullAria: `${wdFull}, ${p.d} ${monFull}`
      };
    }
    const wdShort = CARD_WEEKDAYS_EN[dow] || '';
    const wdFull = CARD_WEEKDAYS_FULL_EN[dow] || wdShort;
    const monFull = FULL_MONTHS_EN[p.m - 1] || SHORT_MONTHS_EN[p.m - 1] || String(p.m);
    return {
      weekdayShort: wdShort,
      dateShort,
      fullAria: `${wdFull}, ${monFull} ${p.d}`
    };
  }

  function renderCardRouteDateHtml(isoStr, isHe) {
    const parts = formatCardDateWithWeekdayParts(isoStr, isHe);
    const isoAttr = escapeHtml(isoStr || '');
    if (!parts.weekdayShort) {
      return `<span class="route-date" data-iso-date="${isoAttr}">${escapeHtml(parts.dateShort)}</span>`;
    }
    return `<span class="route-date" data-iso-date="${isoAttr}" aria-label="${escapeHtml(parts.fullAria)}"><span class="route-weekday">${escapeHtml(parts.weekdayShort)}</span><span class="route-date-sep" aria-hidden="true">, </span><span class="route-date-num">${escapeHtml(parts.dateShort)}</span></span>`;
  }

  function normalizeSortByValue(raw) {
    const u = String(raw || 'RECOMMENDED').trim().toUpperCase();
    if (u === 'DATE_ASC' || u === 'POINTS_LOW_TO_HIGH') return u;
    return 'RECOMMENDED';
  }

  function normalizeWeekendTimeframeValue(raw) {
    if (raw === null || raw === undefined) return null;
    const u = String(raw).trim().toUpperCase();
    if (!u || u === 'ALL' || u === 'ALL_YEAR') return null;
    if (u === 'NEXT_30_DAYS') return 'NEXT_30_DAYS';
    if (/^\d{4}-(0[1-9]|1[0-2])$/.test(u)) return u;
    return null;
  }

  const NON_IATA_UPPER_TOKENS = new Set([
    'USA', 'UAE', 'SPA', 'VIP', 'SUN', 'SEA', 'AIR', 'HOT', 'DAY',
    'MAX', 'MIN', 'EST', 'GMT', 'UTC', 'ALL', 'NEW', 'OLD', 'TOP',
    'ONE', 'TWO', 'BBQ', 'DIY', 'LED', 'PDF', 'URL', 'APP', 'OFF',
    'THE', 'AND', 'FOR', 'NOT', 'BUT', 'YOU', 'OUT', 'NOW',
    'JAN', 'FEB', 'MAR', 'APR', 'MAY', 'JUN', 'JUL', 'AUG', 'SEP', 'OCT', 'NOV', 'DEC',
    'MON', 'TUE', 'WED', 'THU', 'FRI', 'SAT'
  ]);

  function stripIataFromCityLabel(rawLabel, iataCode) {
    const code = String(iataCode || '').trim().toUpperCase();
    const isIataToken = (tok) =>
      /^[A-Z]{3}$/.test(tok) && (tok === code || !NON_IATA_UPPER_TOKENS.has(tok));
    let cleaned = String(rawLabel || '')
      .replace(/\s*\(([A-Z]{3}(?:\s*\/\s*[A-Z]{3})*)\)\s*/g, (match, inner) => {
        const tokens = inner.split(/\s*\/\s*/);
        return tokens.every(isIataToken) ? ' ' : match;
      })
      .replace(/(^|[\s\-–—,(])([A-Z]{3}(?:\s*\/\s*[A-Z]{3})+)\b/g, (match, prefix, group) => {
        const tokens = group.split(/\s*\/\s*/);
        return tokens.every(isIataToken) ? prefix : match;
      });
    if (/^[A-Z]{3}$/.test(code)) {
      cleaned = cleaned.replace(
        new RegExp(`(^|[\\s\\-–—/,(])${code}\\b`, 'g'),
        (_m, prefix) => prefix
      );
    }
    cleaned = cleaned.replace(/(^|[\s\-–—/,(])([A-Z]{3})\b/g, (match, prefix, tok) =>
      isIataToken(tok) ? prefix : match
    );
    return cleaned
      .replace(/\s{2,}/g, ' ')
      .replace(/^\s*[-–—/,]\s*/g, '')
      .replace(/\s*[-–—/,]\s*$/g, '')
      .trim();
  }

  function formatNightsLabel(nightsCount, isHe) {
    const n = Number(nightsCount);
    if (n === 1) {
      return isHe ? 'לילה אחד' : '1 night';
    }
    return isHe ? `${nightsCount} לילות` : `${nightsCount} nights`;
  }

  function resolveLocalizedCityShortName(iataCode, fallbackHe, fallbackEn, isHe) {
    const code = String(iataCode || '').trim().toUpperCase();
    if (code === 'TLV') {
      return isHe ? 'תל אביב' : 'Tel Aviv';
    }
    const sel = document.getElementById('select-destination');
    if (sel && code) {
      const metroCode = CARD_AIRPORT_TO_METRO[code] || '';
      const opts = Array.from(sel.options || []);
      const directOpt = opts.find((o) => String(o.value || '').trim().toUpperCase() === code);
      const metroOpt = !directOpt && metroCode
        ? opts.find((o) => String(o.value || '').trim().toUpperCase() === metroCode)
        : null;
      const matchedOpt = directOpt || metroOpt;
      if (matchedOpt) {
        const shortName = formatDestOptionShortName(matchedOpt, isHe);
        if (shortName && shortName.toUpperCase() !== code) {
          return shortName;
        }
      }
    }
    const rawFallback = String((isHe ? fallbackHe : fallbackEn) || '').trim();
    if (rawFallback) {
      const cleaned = stripIataFromCityLabel(rawFallback.split(',')[0], code);
      if (cleaned) return cleaned;
    }
    if (!isHe && code && typeof GOOGLE_FLIGHTS_PLACE_NAMES === 'object' && GOOGLE_FLIGHTS_PLACE_NAMES[code]) {
      return stripIataFromCityLabel(String(GOOGLE_FLIGHTS_PLACE_NAMES[code]).split(',')[0], code);
    }
    return code || (isHe ? 'יעד' : 'Destination');
  }

  function resolveOpenJawLegLabels(destIata, retOrigIata, fallbackDestHe, fallbackDestEn, isHe) {
    const destCode = String(destIata || '').trim().toUpperCase();
    const retCode = String(retOrigIata || destCode).trim().toUpperCase();
    const compactCity = (label, code) => {
      const primary = String(label || '').split('/')[0].trim();
      const cleaned = stripIataFromCityLabel(primary || label, code);
      return cleaned || stripIataFromCityLabel(label, code) || String(label || '').trim();
    };
    const rawDest = resolveLocalizedCityShortName(destCode, fallbackDestHe, fallbackDestEn, isHe);
    const rawRet = resolveLocalizedCityShortName(retCode, '', '', isHe);
    let destLabel = compactCity(rawDest, destCode);
    let retLabel = compactCity(rawRet, retCode);
    if (destCode && retCode && destCode !== retCode && destLabel.toLowerCase() === retLabel.toLowerCase()) {
      const airportMap = isHe ? AIRPORT_DISPLAY_LABELS_HE : AIRPORT_DISPLAY_LABELS_EN;
      if (airportMap[destCode]) destLabel = airportMap[destCode];
      if (airportMap[retCode]) retLabel = airportMap[retCode];
      if (destLabel.toLowerCase() === retLabel.toLowerCase()) {
        const fbDest = stripIataFromCityLabel(isHe ? fallbackDestHe : fallbackDestEn, destCode);
        if (fbDest && fbDest.toLowerCase() !== retLabel.toLowerCase()) {
          destLabel = fbDest;
        }
      }
    }
    return { destLabel, retLabel };
  }

  function computeProposalRating10(ctos100, isHe) {
    const rawNum = Number(ctos100);
    const score10 = Number((Math.max(10, Math.min(100, rawNum || 10)) / 10).toFixed(1));
    const score10Str = score10.toFixed(1);
    let tierKey = 'basic';
    let wordHe = 'בסיסי';
    let wordEn = 'Basic';
    if (score10 >= 8.0) {
      tierKey = 'excellent';
      wordHe = 'מעולה';
      wordEn = 'Excellent';
    } else if (score10 >= 6.5) {
      tierKey = 'very_good';
      wordHe = 'טוב מאוד';
      wordEn = 'Very Good';
    } else if (score10 >= 5.0) {
      tierKey = 'good';
      wordHe = 'טוב';
      wordEn = 'Good';
    }
    return {
      score10,
      score10Str,
      tierKey,
      tierCss: tierKey.replace('_', '-'),
      word: isHe ? wordHe : wordEn,
      subtitle: isHe ? 'דירוג משוקלל' : 'Weighted rating',
      barPct: Math.max(10, Math.min(100, Math.round(score10 * 10)))
    };
  }

  function setDestPickerOpen(open) {
    if (open) {
      if (state.isDateRangePickerOpen) {
        closeDateRangePicker({ restoreFocus: false });
      }
      if (state.isCalendarVisible) {
        setCalendarVisibility(false, { restoreFocus: false });
      }
      setDesktopMenuOpen(false);
    }
    state.isDestPickerOpen = Boolean(open);
    const popoverEl = document.getElementById('dest-picker-popover');
    const toggleBtn = document.getElementById('btn-dest-picker-toggle');
    const filterInput = document.getElementById('input-dest-filter');
    if (popoverEl) {
      if (state.isDestPickerOpen) {
        popoverEl.removeAttribute('hidden');
        popoverEl.style.display = 'flex';
      } else {
        popoverEl.setAttribute('hidden', '');
        popoverEl.style.display = 'none';
      }
    }
    if (toggleBtn) {
      toggleBtn.setAttribute('aria-expanded', state.isDestPickerOpen ? 'true' : 'false');
    }
    if (!state.isDestPickerOpen && state.destFilterQuery) {
      state.destFilterQuery = '';
      if (filterInput) filterInput.value = '';
    }
    renderDestinationMultiSelect();
    if (
      state.isDestPickerOpen &&
      filterInput &&
      typeof window !== 'undefined' &&
      window.innerWidth >= 768
    ) {
      setTimeout(() => {
        filterInput.focus();
      }, 30);
    }
  }

  function renderDestinationMultiSelect() {
    const isHe = state.locale === 'he';
    const selectEl = document.getElementById('select-destination');
    const summaryEl = document.getElementById('dest-picker-summary');
    const chipsEl = document.getElementById('dest-selected-chips');
    const listEl = document.getElementById('dest-options-list');
    const filterInput = document.getElementById('input-dest-filter');

    if (filterInput) {
      filterInput.placeholder = isHe
        ? 'חפשו עיר או מדינה (למשל רומא, יוון)...'
        : 'Search city or country (e.g. Rome, Greece)...';
    }
    if (!selectEl) return;

    const optionsByCode = new Map();
    const allOptions = Array.from(selectEl.options || []);
    allOptions.forEach((opt) => {
      const code = String(opt.value || '').trim().toUpperCase();
      if (code) optionsByCode.set(code, opt);
    });

    const selectedCodes = Array.isArray(state.selectedDestinations)
      ? state.selectedDestinations
      : [];
    const selectedSet = new Set(selectedCodes);
    const isAnywhere = selectedSet.size === 0;

    if (summaryEl) {
      if (isAnywhere) {
        summaryEl.textContent = isHe
          ? '🌍 כל היעדים הפתוחים'
          : '🌍 All Open Destinations';
      } else if (selectedCodes.length === 1) {
        const oneOpt = optionsByCode.get(selectedCodes[0]);
        summaryEl.textContent = oneOpt
          ? formatDestOptionCleanLabel(oneOpt, isHe)
          : selectedCodes[0];
      } else {
        const previewNames = selectedCodes
          .slice(0, 3)
          .map((c) => formatDestOptionShortName(optionsByCode.get(c), isHe) || c);
        const extra = selectedCodes.length > 3 ? ` +${selectedCodes.length - 3}` : '';
        summaryEl.textContent = isHe
          ? `✈️ ${selectedCodes.length} יעדים נבחרו: ${previewNames.join(', ')}${extra}`
          : `✈️ ${selectedCodes.length} destinations: ${previewNames.join(', ')}${extra}`;
      }
    }

    document.querySelectorAll('#dest-quick-chips .dest-quick-chip').forEach((chipBtn) => {
      const qCode = String(chipBtn.getAttribute('data-dest-quick') || '').trim().toUpperCase();
      const isMatch = qCode === 'ANYWHERE' ? isAnywhere : selectedSet.has(qCode);
      chipBtn.classList.toggle('active', isMatch);
      chipBtn.setAttribute('aria-pressed', isMatch ? 'true' : 'false');
    });

    if (chipsEl) {
      if (isAnywhere) {
        chipsEl.setAttribute('hidden', '');
        chipsEl.style.display = 'none';
        chipsEl.innerHTML = '';
      } else {
        chipsEl.removeAttribute('hidden');
        chipsEl.style.display = 'flex';
        const chipsHtml = selectedCodes
          .map((code) => {
            const opt = optionsByCode.get(code);
            const shortName = formatDestOptionShortName(opt, isHe) || code;
            const icon = DESTINATION_ICONS[code] || '✈️';
            return `<button type="button" class="dest-chip" data-remove-dest="${escapeHtml(code)}" title="${isHe ? 'הסר יעד' : 'Remove destination'}"><span>${icon} ${escapeHtml(shortName)}</span><span aria-hidden="true">✕</span></button>`;
          })
          .join('');
        const clearBtnHtml = `<button type="button" class="dest-chip dest-chip-clear-all" id="btn-dest-clear-all">${isHe ? 'נקה הכל' : 'All open'}</button>`;
        chipsEl.innerHTML = chipsHtml + clearBtnHtml;
      }
    }

    if (listEl) {
      const q = String(state.destFilterQuery || '').trim().toLowerCase();
      const matchingOpts = allOptions.filter((opt) => {
        if (!q) return true;
        const code = String(opt.value || '').toLowerCase();
        const heTxt = String(opt.getAttribute('data-he') || '').toLowerCase();
        const enTxt = String(opt.getAttribute('data-en') || '').toLowerCase();
        const rawTxt = String(opt.textContent || '').toLowerCase();
        return code.includes(q) || heTxt.includes(q) || enTxt.includes(q) || rawTxt.includes(q);
      });

      if (matchingOpts.length === 0) {
        listEl.innerHTML = `<p class="dest-options-empty">${isHe ? 'לא נמצאו יעדים התואמים לסינון.' : 'No matching destinations found.'}</p>`;
      } else {
        listEl.innerHTML = matchingOpts
          .map((opt) => {
            const code = String(opt.value || '').trim().toUpperCase();
            const isOptSelected = code === 'ANYWHERE' ? isAnywhere : selectedSet.has(code);
            const labelTxt = formatDestOptionCleanLabel(opt, isHe);
            const icon = code === 'ANYWHERE' ? '' : (DESTINATION_ICONS[code] ? `${DESTINATION_ICONS[code]} ` : '');
            return `
              <button type="button" class="dest-option-row${isOptSelected ? ' is-selected' : ''}" role="option" aria-selected="${isOptSelected ? 'true' : 'false'}" data-dest-option="${escapeHtml(code)}">
                <span class="dest-option-main">
                  <span class="dest-option-check" aria-hidden="true">${isOptSelected ? '✓' : ''}</span>
                  <span class="dest-option-label">${icon}${escapeHtml(labelTxt)}</span>
                </span>
              </button>
            `;
          })
          .join('');
      }
    }
  }

  function toggleDestinationSelection(code) {
    const norm = String(code || '').trim().toUpperCase();
    if (!norm || norm === 'ANYWHERE' || norm === 'ALL') {
      state.selectedDestinations = [];
    } else {
      const next = Array.isArray(state.selectedDestinations)
        ? state.selectedDestinations.slice()
        : [];
      const idx = next.indexOf(norm);
      if (idx >= 0) {
        next.splice(idx, 1);
      } else {
        next.push(norm);
      }
      state.selectedDestinations = next;
    }
    syncNativeSelectFromDestState();
    renderDestinationMultiSelect();
    syncSearchDirtyState();
  }

  function isTextEntryControl(el) {
    if (!el || !el.tagName) return false;
    const tag = el.tagName.toUpperCase();
    if (tag === 'TEXTAREA') return true;
    if (tag !== 'INPUT') return false;
    const t = String(el.type || 'text').toLowerCase();
    return t !== 'checkbox' && t !== 'radio' && t !== 'button' && t !== 'submit' && t !== 'reset';
  }

  function bindKeyboardViewportGuard() {
    document.addEventListener('focusin', (ev) => {
      if (typeof window !== 'undefined' && window.innerWidth < 1024 && isTextEntryControl(ev.target)) {
        document.body.classList.add('is-keyboard-open');
      }
    });
    document.addEventListener('focusout', (ev) => {
      if (isTextEntryControl(ev.relatedTarget)) {
        return;
      }
      document.body.classList.remove('is-keyboard-open');
    });
    if (typeof window !== 'undefined') {
      let lastWasDesktopViewport = window.innerWidth >= 1024;
      const syncViewportOverlaysOnResize = () => {
        const nowDesktop = window.innerWidth >= 1024;
        const crossed1024 = nowDesktop !== lastWasDesktopViewport;
        lastWasDesktopViewport = nowDesktop;
        if (nowDesktop) {
          document.body.classList.remove('is-keyboard-open');
          if (state.isMobileMoreOpen) {
            setMobileMoreOpen(false);
          }
        }
        closeSearchFiltersOnBreakpointCross();
        if (!nowDesktop && (crossed1024 || state.desktopMenuMode !== 'closed')) {
          setDesktopMenuOpen(false);
        }
        syncBodyScrollLock();
        closeProfileSheetOnBreakpointCross();
      };
      window.addEventListener('resize', syncViewportOverlaysOnResize);
      if (typeof window.matchMedia === 'function') {
        /* The card has three layouts (see resolveCardLayoutKey). Two media queries decide between them and
           both can flip on one resize, so the cards are re-rendered only when the layout itself changed. */
        let lastCardLayoutKey = resolveCardLayoutKey();
        const onCardLayoutChange = () => {
          const nextCardLayoutKey = resolveCardLayoutKey();
          if (nextCardLayoutKey === lastCardLayoutKey) {
            return;
          }
          lastCardLayoutKey = nextCardLayoutKey;
          renderProposals();
          if (window.FVP_M6 && typeof window.FVP_M6.onLocaleChanged === 'function') {
            window.FVP_M6.onLocaleChanged(state.locale);
          }
        };
        [deskCompactMediaQuery(), wideCardMediaQuery()].forEach((queryText) => {
          const layoutQuery = window.matchMedia(queryText);
          if (typeof layoutQuery.addEventListener === 'function') {
            layoutQuery.addEventListener('change', onCardLayoutChange);
          } else if (typeof layoutQuery.addListener === 'function') {
            layoutQuery.addListener(onCardLayoutChange);
          }
        });
      }
      if (window.visualViewport) {
        window.visualViewport.addEventListener('resize', () => {
          syncViewportOverlaysOnResize();
          if (window.innerWidth >= 1024) {
            return;
          }
          const shrunk = window.innerHeight - window.visualViewport.height > 140;
          if (shrunk) {
            document.body.classList.add('is-keyboard-open');
          } else if (!isTextEntryControl(document.activeElement)) {
            document.body.classList.remove('is-keyboard-open');
          }
        });
      }
    }
  }

  function suggestFrameworkByAge(ageYears) {
    const age = Number(ageYears) || 0;
    if (age < 3) return 'DAYCARE_SUPERVISED';
    if (age < 6) return 'MUNICIPAL_GAN';
    if (age < 9) return 'ELEMENTARY_1_3';
    if (age < 12) return 'ELEMENTARY_4_6';
    if (age < 15) return 'MIDDLE_SCHOOL_7_9';
    return 'HIGH_SCHOOL_10_12';
  }

  function formatGenericChildTitle(idx) {
    return state.locale === 'he' ? `ילד/ה #${idx + 1}` : `Child #${idx + 1}`;
  }

  function buildHouseholdPassengerSummary(profileObj, itineraryObj, isHe) {
    const adults = Math.max(1, Number((profileObj && profileObj.adults_count) || 2));
    const children = Array.isArray(profileObj && profileObj.children) ? profileObj.children : [];
    const rawLapInfants = children.filter(
      (c) =>
        Number(c.child_age_years ?? 6) < 2 &&
        String(c.passenger_Current_type || '').toUpperCase() !== 'INFANT_SEAT'
    ).length;
    const fallbackSeated = adults + (children.length - Math.min(adults, rawLapInfants));
    const rawBackendSeated = Number(itineraryObj && itineraryObj.seated_passengers_count);
    const seatedCount =
      Number.isFinite(rawBackendSeated) && rawBackendSeated >= 1
        ? Math.round(rawBackendSeated)
        : fallbackSeated;
    const totalTravelers = Math.max(adults + children.length, seatedCount);
    const infantsLap = Math.max(0, totalTravelers - seatedCount);
    const seatedChildren = Math.max(0, seatedCount - adults);

    const seatsLabelHe = seatedCount === 1 ? 'מושב 1' : `${seatedCount} מושבים`;
    const seatsLabelEn = seatedCount === 1 ? '1 seat' : `${seatedCount} seats`;
    const infantsLabelHe = infantsLap === 1 ? 'תינוק ללא מושב' : `${infantsLap} תינוקות ללא מושב`;
    const infantsLabelEn = infantsLap === 1 ? '1 lap infant' : `${infantsLap} lap infants`;
    const adultsLabelHe = adults === 1 ? 'מבוגר 1' : `${adults} מבוגרים`;
    const adultsLabelEn = adults === 1 ? '1 adult' : `${adults} adults`;
    const childrenLabelHe = seatedChildren === 1 ? 'ילד/ה 1' : `${seatedChildren} ילדים`;
    const childrenLabelEn = seatedChildren === 1 ? '1 child' : `${seatedChildren} children`;

    let paxSummaryText = '';
    if (infantsLap > 0) {
      paxSummaryText = isHe
        ? `${totalTravelers} נוסעים (${seatsLabelHe} + ${infantsLabelHe})`
        : `${totalTravelers} travelers (${seatsLabelEn} + ${infantsLabelEn})`;
    } else if (seatedChildren > 0) {
      paxSummaryText = isHe
        ? `${totalTravelers} נוסעים (${adultsLabelHe} + ${childrenLabelHe})`
        : `${totalTravelers} travelers (${adultsLabelEn} + ${childrenLabelEn})`;
    } else if (seatedCount !== adults) {
      paxSummaryText = isHe
        ? `${totalTravelers} נוסעים (${seatsLabelHe})`
        : `${totalTravelers} travelers (${seatsLabelEn})`;
    } else {
      paxSummaryText = isHe ? `עבור ${adultsLabelHe}` : `For ${adultsLabelEn}`;
    }
    return { adults, infantsLap, seatedChildren, seatedCount, totalTravelers, paxSummaryText };
  }

  function classifyFareByAge(ageYears) {
    const age = Number(ageYears) || 0;
    if (age < 2) return state.locale === 'he' ? 'תינוק (גיל <2)' : 'Infant (<2)';
    if (age < 12) return state.locale === 'he' ? 'ילד/ה (גילאי 2–11)' : 'Child (2–11)';
    return state.locale === 'he' ? 'נוער (גילאי 12–18)' : 'Youth (12–18)';
  }

  async function apiGet(path) {
    const resp = await fetch(path, {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store'
    });
    if (!resp.ok) {
      let errText = '';
      try {
        errText = await resp.text();
      } catch (_ignore) {
        errText = '';
      }
      const err = new Error(`GET ${path} failed (${resp.status})`);
      err.status = resp.status;
      err.bodyText = errText;
      if (errText) {
        try {
          err.payload = JSON.parse(errText);
        } catch (_ignore) {
          // Non-JSON error body
        }
      }
      throw err;
    }
    return resp.json();
  }

  async function apiSend(method, path, bodyObj, extraHeaders, requestOpts) {
    const hdrs = { 'Content-Type': 'application/json' };
    if (state.auth && state.auth.csrfToken) {
      hdrs['X-CSRF-Token'] = state.auth.csrfToken;
    }
    try {
      if (typeof localStorage !== 'undefined' && localStorage.getItem('fvp_ignore_analytics_v1') === '1') {
        hdrs['X-Analytics-Ignore'] = '1';
      }
    } catch (_ignoreStorageErr) {
      // Ignore storage access errors in restricted contexts
    }
    if (extraHeaders && typeof extraHeaders === 'object') {
      Object.keys(extraHeaders).forEach((k) => {
        if (extraHeaders[k] !== undefined && extraHeaders[k] !== null) {
          hdrs[k] = String(extraHeaders[k]);
        }
      });
    }
    const fetchInit = {
      method,
      credentials: 'same-origin',
      cache: 'no-store',
      headers: hdrs,
      body: JSON.stringify(bodyObj || {})
    };
    if (requestOpts && requestOpts.signal) {
      fetchInit.signal = requestOpts.signal;
    }
    const resp = await fetch(path, fetchInit);
    if (!resp.ok) {
      const errText = await resp.text();
      const err = new Error(`${method} ${path} failed (${resp.status}): ${errText}`);
      err.status = resp.status;
      err.bodyText = errText;
      if (errText) {
        try {
          err.payload = JSON.parse(errText);
        } catch (_ignore) {
          // Non-JSON error body
        }
      }
      throw err;
    }
    return resp.json();
  }

  function extractApiErrorDetail(err) {
    if (!err) return '';
    if (err.bodyText) {
      try {
        const parsed = JSON.parse(err.bodyText);
        const msg = parsed && (typeof parsed.detail === 'string' ? parsed.detail : typeof parsed.error === 'string' ? parsed.error : '');
        if (msg) {
          return msg.trim();
        }
      } catch (_ignore) {
        // Non-JSON error body
      }
    }
    return '';
  }

  let autoAdjustPulseTimer = null;

  function pulseHolidayDurationAdjusted() {
    const durEl = document.getElementById('controls-holiday-duration');
    if (!durEl) return;
    durEl.classList.remove('is-auto-adjusted');
    void durEl.offsetWidth;
    durEl.classList.add('is-auto-adjusted');
    if (autoAdjustPulseTimer) clearTimeout(autoAdjustPulseTimer);
    autoAdjustPulseTimer = setTimeout(() => {
      durEl.classList.remove('is-auto-adjusted');
    }, 900);
  }

  function applyHolidayDurationDefault(holidayDaysOrObj, opts) {
    const options = opts || {};
    const forceBoth = Boolean(options.forceBoth);
    const isObj = holidayDaysOrObj && typeof holidayDaysOrObj === 'object';
    const calMode = isObj ? String(holidayDaysOrObj.calendarMode || holidayDaysOrObj.calendar_mode || '').toUpperCase() : '';
    const isWorkplace = calMode === 'WORKPLACE';
    const holidayCode = isObj ? String(holidayDaysOrObj.holidayCode || holidayDaysOrObj.holiday_code || '').toUpperCase() : '';
    const maxInput = document.getElementById('input-max-nights');
    const minInput = document.getElementById('input-min-nights');

    if (isWorkplace) {
      const recPair = WORKPLACE_RECOMMENDED_NIGHTS_CLIENT[holidayCode] || null;
      const recMinRaw = isObj
        ? (holidayDaysOrObj.recommendedMinNights ?? holidayDaysOrObj.recommended_min_nights ?? (recPair ? recPair[0] : null))
        : null;
      const recMaxRaw = isObj
        ? (holidayDaysOrObj.recommendedMaxNights ?? holidayDaysOrObj.recommended_max_nights ?? (recPair ? recPair[1] : null))
        : null;
      const coreDays = Math.max(1, Math.round(Number(isObj ? (holidayDaysOrObj.holidayDays ?? holidayDaysOrObj.holiday_days) : holidayDaysOrObj) || 7));
      const fallbackMax = Math.min(45, Math.max(1, Math.round(Number(isObj ? (holidayDaysOrObj.recommendedTripDays ?? holidayDaysOrObj.recommended_trip_days ?? coreDays) : coreDays) || 7)));
      const fallbackMin = Math.min(coreDays <= 2 ? 2 : 4, fallbackMax);
      const targetMin = Math.min(45, Math.max(1, Math.round(Number(recMinRaw ?? fallbackMin))));
      const targetMax = Math.min(45, Math.max(targetMin, Math.round(Number(recMaxRaw ?? fallbackMax))));

      if (forceBoth) {
        if (minInput) minInput.value = String(targetMin);
        if (maxInput) maxInput.value = String(targetMax);
        pulseHolidayDurationAdjusted();
      } else {
        if (!state.userEditedMaxNights && maxInput) {
          maxInput.value = String(targetMax);
        }
        if (!state.userEditedMinNights && minInput) {
          const effMax = maxInput ? Number(maxInput.value || targetMax) : targetMax;
          minInput.value = String(Math.min(targetMin, Math.max(1, effMax)));
        }
      }
      syncDurationPresetsUi();
      syncSearchFiltersSummary();
      return;
    }

    const coreDays = Math.max(
      1,
      Math.round(Number(isObj ? (holidayDaysOrObj.holidayDays ?? holidayDaysOrObj.holiday_days) : holidayDaysOrObj) || 7)
    );
    const daysNum = Math.min(45, Math.max(1, coreDays));
    const defaultMinCap = 4;
    if (maxInput && (forceBoth || !state.userEditedMaxNights)) {
      maxInput.value = String(daysNum);
    }
    if (minInput) {
      if (forceBoth || !state.userEditedMinNights) {
        minInput.value = String(Math.min(defaultMinCap, daysNum));
      } else if (Number(minInput.value || 1) > daysNum && !state.userEditedMaxNights) {
        minInput.value = String(daysNum);
      }
    }
    syncDurationPresetsUi();
    syncSearchFiltersSummary();
  }

  function getActiveWorkplaceCatalog() {
    if (
      state.workplaceCatalog &&
      Array.isArray(state.workplaceCatalog.holiday_groups) &&
      state.workplaceCatalog.holiday_groups.length > 0
    ) {
      return state.workplaceCatalog;
    }
    const built = buildUpcomingWorkplaceCatalogClient(getAsOfOverrideIso() || getReferenceToday());
    state.workplaceCatalog = built;
    return built;
  }

  function findWorkplaceHolidayItem(code) {
    const norm = String(code || '').trim().toUpperCase();
    const cat = getActiveWorkplaceCatalog();
    if (cat.best_year_option && cat.best_year_option.holiday_code === norm) {
      return cat.best_year_option;
    }
    const found = (cat.catalog_items || []).find((it) => it.holiday_code === norm);
    return found || null;
  }

  function renderWorkplaceHolidayBrief() {
    const briefEl = document.getElementById('workplace-holiday-brief');
    if (!briefEl) return;
    const isWp = isWorkplaceModeProfile(state.profile);
    const isHolidayMode = state.dateSelectionMode === 'HOLIDAY_DIRECT_INTENT';
    if (!isWp || !isHolidayMode || state.smartPreset === 'WEEKEND_GETAWAY') {
      briefEl.hidden = true;
      briefEl.style.display = 'none';
      briefEl.innerHTML = '';
      return;
    }
    const selectEl = document.getElementById('select-direct-holiday');
    const code =
      state.smartPreset === 'BEST_YEAR_MAXIMIZER'
        ? 'BEST_YEAR_MAXIMIZER'
        : ((selectEl && selectEl.value) || 'BEST_YEAR_MAXIMIZER');
    const item = findWorkplaceHolidayItem(code);
    if (!item) {
      briefEl.hidden = true;
      briefEl.style.display = 'none';
      return;
    }
    const isHe = state.locale === 'he';
    const recMin = item.recommended_min_nights || 3;
    const recMax = item.recommended_max_nights || 15;
    const nightsRangeHtml = `<strong dir="ltr">${escapeHtml(recMin)}–${escapeHtml(recMax)}</strong> ${isHe ? 'לילות' : 'nights'}`;

    let bodyHtml = '';
    let isFeatured = false;

    if (code === 'BEST_YEAR_MAXIMIZER') {
      isFeatured = true;
      bodyHtml = `
        <span class="brief-main-line">
          ${
            isHe
              ? `✨ סורק את כל חגי המשק ואיחודי החגים בשנה הקרובה · טווח מומלץ: ${nightsRangeHtml}`
              : `✨ Scans all Israeli workplace holidays & bridges over the next 12 months · Recommended: ${nightsRangeHtml}`
          }
        </span>
      `;
    } else if (item.holiday_group === 'MEGA_BRIDGES' || item.is_mega_vacation) {
      isFeatured = true;
      const mergedNames = (item.merged_holidays || []).map((m) =>
        isHe ? (m.short_name_he || m.name_he) : (m.short_name_en || m.name_en)
      );
      const chainText = mergedNames.length > 0 ? mergedNames.join(' → ') : (isHe ? item.name_he : item.name_en);
      const spanTxt = formatCompactDateRange(
        item.recommended_window_start || item.start_date,
        item.recommended_window_end || item.end_date,
        isHe
      );
      bodyHtml = `
        <span class="brief-main-line">
          🌉 <strong>${escapeHtml(chainText)}</strong> · ${escapeHtml(spanTxt)} · ${isHe ? 'טווח מומלץ:' : 'Recommended:'} ${nightsRangeHtml}
        </span>
      `;
    } else {
      const spanTxt = formatCompactDateRange(
        item.recommended_window_start || item.start_date,
        item.recommended_window_end || item.end_date,
        isHe
      );
      bodyHtml = `
        <span class="brief-main-line">
          📅 ${escapeHtml(spanTxt)} · ${isHe ? 'טווח מומלץ:' : 'Recommended:'} ${nightsRangeHtml}
        </span>
      `;
    }

    briefEl.classList.toggle('is-featured', isFeatured);
    briefEl.innerHTML = bodyHtml;
    briefEl.hidden = false;
    briefEl.style.display = 'flex';
  }

  function syncWorkdaysBudgetUi() {
    const budgetWrap = document.getElementById('controls-workday-budget');
    const clearBtn = document.getElementById('btn-clear-workdays-budget');
    const inputEl = document.getElementById('input-max-workdays-off');
    const isWp = isWorkplaceModeProfile(state.profile);
    const show = isWp && !isOneWaySearchMode();

    if (budgetWrap) {
      budgetWrap.hidden = !show;
      budgetWrap.style.display = show ? 'flex' : 'none';
    }
    const val = state.maxWorkdaysOffBudget;
    const hasVal = val !== null && Number.isFinite(val);
    if (inputEl && document.activeElement !== inputEl) {
      inputEl.value = hasVal ? String(val) : '';
    }
    if (clearBtn) {
      clearBtn.hidden = !hasVal;
      clearBtn.style.display = hasVal ? 'inline-flex' : 'none';
    }
    document.querySelectorAll('#workday-budget-presets .budget-preset-pill').forEach((btn) => {
      const presetRaw = btn.getAttribute('data-budget-preset');
      const isMatch =
        presetRaw === ''
          ? !hasVal
          : hasVal && Math.abs(Number(presetRaw) - val) < 1e-6;
      btn.classList.toggle('active', isMatch);
      btn.setAttribute('aria-pressed', isMatch ? 'true' : 'false');
    });
  }

  function setWorkdaysBudgetValue(rawVal, triggerSearch, searchOpts) {
    if (rawVal === null || rawVal === undefined || String(rawVal).trim() === '') {
      state.maxWorkdaysOffBudget = null;
    } else {
      const parsed = Number(rawVal);
      if (!Number.isFinite(parsed) || parsed < 0) {
        return;
      }
      state.maxWorkdaysOffBudget = Math.min(45, Math.round(parsed * 2) / 2);
    }
    syncWorkdaysBudgetUi();
    syncSearchFiltersSummary();
    if (triggerSearch) {
      runVacationSearch(searchOpts);
    } else {
      syncSearchDirtyState();
    }
  }

  function syncWorkplaceHolidayControlsVisibility() {
    const isWp = isWorkplaceModeProfile(state.profile);
    if (!isWp && state.maxWorkdaysOffBudget !== null) {
      state.maxWorkdaysOffBudget = null;
      const inputEl = document.getElementById('input-max-workdays-off');
      if (inputEl) inputEl.value = '';
    }
    renderWorkplaceHolidayBrief();
    syncWorkdaysBudgetUi();
  }

  function populateHolidaySelector(holidaysList, opts) {
    const options = opts || {};
    const selectEl = document.getElementById('select-direct-holiday');
    if (!selectEl) return;

    const prevVal = selectEl.value;
    const isHe = state.locale === 'he';
    const fallbackCalMode = isWorkplaceModeProfile(state.profile) ? 'WORKPLACE' : 'MOE';
    const bestLabelHe = '✨ החופשה הכי משתלמת בשנה הקרובה';
    const bestLabelEn = '✨ Best Value Vacation This Year';

    if (fallbackCalMode === 'WORKPLACE') {
      const catalog = getActiveWorkplaceCatalog();
      const rawBestOpt = catalog.best_year_option;
      const bestOpt = rawBestOpt
        ? { ...rawBestOpt, label_he: bestLabelHe, label_en: bestLabelEn, name_he: bestLabelHe, name_en: bestLabelEn }
        : null;
      const groups = Array.isArray(catalog.holiday_groups) ? catalog.holiday_groups : [];
      const indGroup = groups.find((g) => g.group_id === 'INDIVIDUAL_HOLIDAYS') || { items: [] };
      const megaGroup = groups.find((g) => g.group_id === 'MEGA_BRIDGES') || { items: [] };
      const allItems = [
        ...(bestOpt ? [bestOpt] : []),
        ...(indGroup.items || []),
        ...(megaGroup.items || [])
      ];
      if (allItems.length === 0) return;

      const hasPrev =
        Boolean(options.preserveSelection) &&
        allItems.some((h) => h.holiday_code === prevVal);
      const defaultCode =
        (bestOpt && bestOpt.holiday_code) ||
        (indGroup.items && indGroup.items[0] && indGroup.items[0].holiday_code) ||
        allItems[0].holiday_code;
      const activeCode = hasPrev ? prevVal : defaultCode;

      const buildOptionHtml = (h, grpTag) => {
        const selAttr = h.holiday_code === activeCode ? ' selected' : '';
        const labelHe = formatHolidayOptionLabel(h, true);
        const labelEn = formatHolidayOptionLabel(h, false);
        const text = isHe ? labelHe : labelEn;
        const recDays = h.recommended_trip_days ?? h.holiday_days ?? 7;
        const recMin = h.recommended_min_nights ?? (WORKPLACE_RECOMMENDED_NIGHTS_CLIENT[h.holiday_code] || [4, 7])[0];
        const recMax = h.recommended_max_nights ?? (WORKPLACE_RECOMMENDED_NIGHTS_CLIENT[h.holiday_code] || [4, 7])[1];
        const wpCostAttr = h.recommended_workdays_cost !== undefined && h.recommended_workdays_cost !== null ? String(h.recommended_workdays_cost) : '';
        const wpSavedAttr = h.recommended_workdays_saved !== undefined && h.recommended_workdays_saved !== null ? String(h.recommended_workdays_saved) : '';
        const wpRatioAttr = h.recommended_efficiency_ratio !== undefined && h.recommended_efficiency_ratio !== null ? String(h.recommended_efficiency_ratio) : '';
        const ykAttr = h.includes_yom_kippur_abroad ? 'true' : 'false';
        return `<option value="${escapeHtml(h.holiday_code)}"${selAttr} data-holiday-group="${escapeHtml(grpTag)}" data-year="${escapeHtml(h.target_year || '')}" data-days="${escapeHtml(h.holiday_days || recDays)}" data-rec-days="${escapeHtml(recDays)}" data-rec-min-nights="${escapeHtml(recMin)}" data-rec-max-nights="${escapeHtml(recMax)}" data-includes-yk-abroad="${ykAttr}" data-workdays-cost="${escapeHtml(wpCostAttr)}" data-workdays-saved="${escapeHtml(wpSavedAttr)}" data-efficiency-ratio="${escapeHtml(wpRatioAttr)}" data-calendar-mode="WORKPLACE" data-start="${escapeHtml(h.start_date || '')}" data-end="${escapeHtml(h.end_date || '')}" data-he="${escapeHtml(labelHe)}" data-en="${escapeHtml(labelEn)}">${escapeHtml(text)}</option>`;
      };

      const bestHtml = bestOpt ? buildOptionHtml(bestOpt, 'best_year') : '';
      const indLabel = isHe ? '📅 חגי משק בודדים' : '📅 Individual Market Holidays';
      const megaLabel = isHe ? '🌉 מגה-חופשות ואיחודי חגים' : '🌉 Mega-Vacations & Holiday Bridges';
      const indHtml = (indGroup.items || []).length
        ? `<optgroup label="${escapeHtml(indLabel)}" data-holiday-group="individual">${indGroup.items.map((h) => buildOptionHtml(h, 'individual')).join('')}</optgroup>`
        : '';
      const megaHtml = (megaGroup.items || []).length
        ? `<optgroup label="${escapeHtml(megaLabel)}" data-holiday-group="mega_bridge">${megaGroup.items.map((h) => buildOptionHtml(h, 'mega_bridge')).join('')}</optgroup>`
        : '';

      selectEl.innerHTML = bestHtml + indHtml + megaHtml;
      selectEl.value = activeCode;

      const chosen = allItems.find((h) => h.holiday_code === activeCode) || allItems[0];
      state.activeHolidayGroup = chosen ? chosen.holiday_group || null : null;
      if (
        options.applyDurationDefault ||
        (!hasPrev && !state.userEditedMaxNights && !state.userEditedMinNights)
      ) {
        applyHolidayDurationDefault(chosen, { forceBoth: Boolean(options.forceBoth) });
      }
      renderWorkplaceHolidayBrief();
      return;
    }

    if (!Array.isArray(holidaysList) || holidaysList.length === 0) return;

    const hasPrev =
      Boolean(options.preserveSelection) &&
      (prevVal === 'BEST_YEAR_MAXIMIZER' || holidaysList.some((h) => h.holiday_code === prevVal));
    const activeCode = hasPrev ? prevVal : 'BEST_YEAR_MAXIMIZER';

    const bestFamSelAttr = activeCode === 'BEST_YEAR_MAXIMIZER' ? ' selected' : '';
    const bestFamOptionHtml = `<option value="BEST_YEAR_MAXIMIZER"${bestFamSelAttr} data-holiday-group="best_year" data-days="7" data-rec-days="7" data-calendar-mode="${escapeHtml(fallbackCalMode)}" data-he="${escapeHtml(bestLabelHe)}" data-en="${escapeHtml(bestLabelEn)}">${escapeHtml(isHe ? bestLabelHe : bestLabelEn)}</option>`;

    selectEl.innerHTML =
      bestFamOptionHtml +
      holidaysList
        .map((h) => {
          const selAttr = h.holiday_code === activeCode ? ' selected' : '';
          const labelHe = formatHolidayOptionLabel(h, true);
          const labelEn = formatHolidayOptionLabel(h, false);
          const text = isHe ? labelHe : labelEn;
          const recDays = h.recommended_trip_days !== undefined && h.recommended_trip_days !== null
            ? h.recommended_trip_days
            : h.holiday_days;
          const calMode = h.calendar_mode || fallbackCalMode;
          const wpCostAttr = h.recommended_workdays_cost !== undefined && h.recommended_workdays_cost !== null
            ? String(h.recommended_workdays_cost)
            : '';
          const wpSavedAttr = h.recommended_workdays_saved !== undefined && h.recommended_workdays_saved !== null
            ? String(h.recommended_workdays_saved)
            : '';
          const wpRatioAttr = h.recommended_efficiency_ratio !== undefined && h.recommended_efficiency_ratio !== null
            ? String(h.recommended_efficiency_ratio)
            : '';
          return `<option value="${escapeHtml(h.holiday_code)}"${selAttr} data-year="${escapeHtml(h.target_year)}" data-days="${escapeHtml(h.holiday_days)}" data-rec-days="${escapeHtml(recDays)}" data-workdays-cost="${escapeHtml(wpCostAttr)}" data-workdays-saved="${escapeHtml(wpSavedAttr)}" data-efficiency-ratio="${escapeHtml(wpRatioAttr)}" data-calendar-mode="${escapeHtml(calMode)}" data-start="${escapeHtml(h.start_date)}" data-end="${escapeHtml(h.end_date)}" data-he="${escapeHtml(labelHe)}" data-en="${escapeHtml(labelEn)}">${escapeHtml(text)}</option>`;
        })
        .join('');

    selectEl.value = activeCode;
    state.activeHolidayGroup = activeCode === 'BEST_YEAR_MAXIMIZER' ? 'BEST_YEAR' : null;
    if (options.applyDurationDefault || (!hasPrev && !state.userEditedMaxNights)) {
      if (activeCode === 'BEST_YEAR_MAXIMIZER') {
        applyHolidayDurationDefault({
          holidayCode: 'BEST_YEAR_MAXIMIZER',
          holidayDays: 7,
          recommendedTripDays: 7,
          calendarMode: fallbackCalMode
        });
      } else {
        const chosen = holidaysList.find((h) => h.holiday_code === activeCode) || holidaysList[0];
        applyHolidayDurationDefault({
          holidayCode: chosen.holiday_code,
          holidayDays: chosen.holiday_days,
          recommendedTripDays: chosen.recommended_trip_days,
          calendarMode: chosen.calendar_mode || fallbackCalMode
        });
      }
    }
    syncWorkplaceHolidayControlsVisibility();
  }

  const DRP_SHORT_HE_BET = [
    'בינו׳', 'בפבר׳', 'במרץ', 'באפר׳', 'במאי', 'ביונ׳',
    'ביול׳', 'באוג׳', 'בספט׳', 'באוק׳', 'בנוב׳', 'בדצמ׳'
  ];
  const DRP_SHORT_EN = [
    'Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun',
    'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'
  ];
  const DRP_DAYS_HE = ['א׳', 'ב׳', 'ג׳', 'ד׳', 'ה׳', 'ו׳', 'ש׳'];
  const DRP_DAYS_EN = ['Su', 'Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa'];
  const DRP_DOW_EN = ['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'];

  function drpFormatMonthTitle(year, month0, isHe) {
    try {
      return new Intl.DateTimeFormat(isHe ? 'he-IL' : 'en-US', {
        month: 'long',
        year: 'numeric',
        timeZone: 'UTC'
      }).format(new Date(Date.UTC(year, month0, 15)));
    } catch (_e) {
      return `${DRP_SHORT_EN[month0] || month0 + 1} ${year}`;
    }
  }

  function drpIsIso(str) {
    return /^\d{4}-\d{2}-\d{2}$/.test(String(str || '').trim());
  }

  function drpToIso(year, month0, day) {
    return `${year}-${String(month0 + 1).padStart(2, '0')}-${String(day).padStart(2, '0')}`;
  }

  function drpParseUtc(iso) {
    if (!drpIsIso(iso)) return null;
    const parts = iso.split('-').map(Number);
    return new Date(Date.UTC(parts[0], parts[1] - 1, parts[2]));
  }

  function drpDiffDays(startIso, endIso) {
    const a = drpParseUtc(startIso);
    const b = drpParseUtc(endIso);
    if (!a || !b) return 0;
    return Math.round((b.getTime() - a.getTime()) / 86400000);
  }

  function drpGetTodayIso() {
    return getAsOfOverrideIso() || getReferenceToday();
  }

  function drpFormatNights(nights, isHe) {
    if (!Number.isFinite(nights) || nights <= 0) return '';
    if (isHe) return nights === 1 ? 'לילה 1' : `${nights} לילות`;
    return nights === 1 ? '1 night' : `${nights} nights`;
  }

  function drpFormatOneWayDays(days, isHe) {
    if (!Number.isFinite(days) || days <= 0) return '';
    if (isHe) return days === 1 ? 'יום אחד' : `${days} ימים`;
    return days === 1 ? '1 day' : `${days} days`;
  }

  const OW_LONG_MONTH_HE_BET = [
    'בינואר', 'בפברואר', 'במרץ', 'באפריל', 'במאי', 'ביוני',
    'ביולי', 'באוגוסט', 'בספטמבר', 'באוקטובר', 'בנובמבר', 'בדצמבר'
  ];
  const OW_LONG_MONTH_EN = [
    'January', 'February', 'March', 'April', 'May', 'June',
    'July', 'August', 'September', 'October', 'November', 'December'
  ];

  function formatOneWayWindowPhrase(depIso, retIso, isHe) {
    if (!drpIsIso(depIso)) return '';
    const d1Obj = drpParseUtc(depIso);
    if (!d1Obj) return '';
    const d1 = d1Obj.getUTCDate();
    const m1 = d1Obj.getUTCMonth();
    const y1 = d1Obj.getUTCFullYear();
    const effRet = drpIsIso(retIso) && retIso >= depIso ? retIso : depIso;
    if (effRet === depIso) {
      return isHe
        ? `ב-${d1} ${OW_LONG_MONTH_HE_BET[m1]}`
        : `on ${d1} ${OW_LONG_MONTH_EN[m1]}`;
    }
    const d2Obj = drpParseUtc(effRet);
    if (!d2Obj) return '';
    const d2 = d2Obj.getUTCDate();
    const m2 = d2Obj.getUTCMonth();
    const y2 = d2Obj.getUTCFullYear();
    if (m1 === m2 && y1 === y2) {
      return isHe
        ? `בין ${d1} ל-${d2} ${OW_LONG_MONTH_HE_BET[m1]}`
        : `between ${d1} and ${d2} ${OW_LONG_MONTH_EN[m1]}`;
    }
    return isHe
      ? `בין ${d1} ${OW_LONG_MONTH_HE_BET[m1]} ל-${d2} ${OW_LONG_MONTH_HE_BET[m2]}`
      : `between ${d1} ${OW_LONG_MONTH_EN[m1]} and ${d2} ${OW_LONG_MONTH_EN[m2]}`;
  }

  function formatOneWayFlexTag(flexDays, isHe) {
    const f = normalizeOneWayFlexDays(flexDays);
    if (f === 0) return isHe ? 'מדויק' : 'Exact';
    if (f === 1) return isHe ? '±1 יום' : '±1 day';
    return isHe ? `±${f} ימים` : `±${f} days`;
  }

  function formatOneWayShortWindow(depIso, retIso, isHe) {
    if (!drpIsIso(depIso)) return '';
    const effRet = drpIsIso(retIso) && retIso >= depIso ? retIso : depIso;
    if (effRet === depIso) return drpFormatTriggerDate(depIso, isHe);
    const dt1 = drpParseUtc(depIso);
    const dt2 = drpParseUtc(effRet);
    if (!dt1 || !dt2) return `${depIso} – ${effRet}`;
    const d1 = dt1.getUTCDate();
    const m1 = dt1.getUTCMonth();
    const y1 = dt1.getUTCFullYear();
    const d2 = dt2.getUTCDate();
    const m2 = dt2.getUTCMonth();
    const y2 = dt2.getUTCFullYear();
    if (m1 === m2 && y1 === y2) {
      return isHe
        ? `${d1}–${d2} ${DRP_SHORT_HE_BET[m1]}`
        : `${DRP_SHORT_EN[m1]} ${d1}–${d2}`;
    }
    return isHe
      ? `${d1} ${DRP_SHORT_HE_BET[m1]} – ${d2} ${DRP_SHORT_HE_BET[m2]}`
      : `${DRP_SHORT_EN[m1]} ${d1} – ${DRP_SHORT_EN[m2]} ${d2}`;
  }

  function formatOneWayTriggerLabel(depIso, retIso, isHe, targetIso, flexDays) {
    const effTarget = drpIsIso(targetIso)
      ? targetIso
      : (drpIsIso(depIso) && drpIsIso(retIso) && retIso >= depIso
        ? addDaysIso(depIso, Math.floor(drpDiffDays(depIso, retIso) / 2))
        : depIso);
    if (!drpIsIso(effTarget)) {
      return isHe ? 'בחרו תאריך לטיסה' : 'Pick a flight date';
    }
    const effRet = drpIsIso(retIso) && retIso >= depIso ? retIso : depIso;
    const days = drpIsIso(depIso) && drpIsIso(effRet) ? drpDiffDays(depIso, effRet) + 1 : 1;
    const expectedWin = computeOneWayWindowFromTarget(effTarget, flexDays);
    const matchesFlexWindow =
      drpIsIso(depIso) &&
      drpIsIso(effRet) &&
      depIso === expectedWin.dep &&
      effRet === expectedWin.ret;
    if (!matchesFlexWindow && days > 1 && drpIsIso(depIso) && drpIsIso(effRet)) {
      const shortWin = formatOneWayShortWindow(depIso, effRet, isHe);
      return isHe
        ? `טווח תאריכים לטיסה: ${shortWin} (${drpFormatOneWayDays(days, true)})`
        : `Flight date range: ${shortWin} (${drpFormatOneWayDays(days, false)})`;
    }
    const flexTag = formatOneWayFlexTag(flexDays, isHe);
    return isHe
      ? `תאריך טיסה: ${drpFormatTriggerDate(effTarget, true)} (${flexTag})`
      : `Flight date: ${drpFormatTriggerDate(effTarget, false)} (${flexTag})`;
  }

  function drpFormatTriggerDate(iso, isHe) {
    if (!drpIsIso(iso)) {
      return isHe ? 'בחרו תאריך' : 'Pick date';
    }
    const dt = drpParseUtc(iso);
    if (!dt) return iso;
    const d = dt.getUTCDate();
    const m = dt.getUTCMonth();
    const y = dt.getUTCFullYear();
    const dow = dt.getUTCDay();
    const refDt = drpParseUtc(drpGetTodayIso());
    const refYear = refDt ? refDt.getUTCFullYear() : y;
    const yrSuffix = y !== refYear ? ` '${String(y).slice(-2)}` : '';
    if (isHe) {
      return `${DRP_DAYS_HE[dow]}, ${d} ${DRP_SHORT_HE_BET[m]}${yrSuffix}`;
    }
    return `${DRP_DOW_EN[dow]}, ${DRP_SHORT_EN[m]} ${d}${yrSuffix}`;
  }

  function drpFormatFullDate(iso, isHe) {
    if (!drpIsIso(iso)) return '';
    const dt = drpParseUtc(iso);
    if (!dt) return iso;
    const d = dt.getUTCDate();
    const m = dt.getUTCMonth();
    const y = dt.getUTCFullYear();
    const dow = dt.getUTCDay();
    if (isHe) {
      return `יום ${DRP_DAYS_HE[dow]}, ${d} ${DRP_SHORT_HE_BET[m]} ${y}`;
    }
    return `${DRP_DOW_EN[dow]}, ${DRP_SHORT_EN[m]} ${d}, ${y}`;
  }

  function drpIsDesktopWide() {
    return typeof window !== 'undefined' && window.innerWidth >= 768;
  }

  function isFlexibleRangeMode() {
    return (
      !isOneWaySearchMode() &&
      state.dateSelectionMode === 'SPECIFIC_DATES' &&
      state.dateWindowMode === 'FLEXIBLE_RANGE'
    );
  }

  function parseYmStr(ym) {
    const m = /^(\d{4})-(\d{2})$/.exec(String(ym || '').trim());
    if (!m) return null;
    const y = Number(m[1]);
    const mo = Number(m[2]);
    if (!Number.isFinite(y) || !Number.isFinite(mo) || mo < 1 || mo > 12) return null;
    return { year: y, month0: mo - 1 };
  }

  function getMonthBoundsIso(year, month0, clampToToday) {
    const first = `${year}-${String(month0 + 1).padStart(2, '0')}-01`;
    const lastDay = new Date(Date.UTC(year, month0 + 1, 0)).getUTCDate();
    const last = `${year}-${String(month0 + 1).padStart(2, '0')}-${String(lastDay).padStart(2, '0')}`;
    let start = first;
    if (clampToToday) {
      const todayIso = drpGetTodayIso();
      if (drpIsIso(todayIso) && todayIso > first && todayIso <= last) {
        start = todayIso;
      }
    }
    let end = last;
    if (start >= end) {
      end = addDaysIso(start, 1);
    }
    return { start, end };
  }

  function ensureDefaultFlexibleRange() {
    if (
      drpIsIso(state.flexWindowStart) &&
      drpIsIso(state.flexWindowEnd) &&
      state.flexWindowEnd > state.flexWindowStart
    ) {
      return;
    }
    const refIso = getAsOfOverrideIso() || getReferenceToday();
    const dt = drpParseUtc(refIso) || new Date();
    const y = dt.getUTCFullYear();
    const m0 = dt.getUTCMonth();
    const d = dt.getUTCDate();
    const startM0 = d === 1 ? m0 : (m0 + 1) % 12;
    const startY = d === 1 ? y : y + (m0 === 11 ? 1 : 0);
    const endM0 = (startM0 + 1) % 12;
    const endY = startY + (startM0 === 11 ? 1 : 0);
    state.flexWindowStart = getMonthBoundsIso(startY, startM0, true).start;
    state.flexWindowEnd = getMonthBoundsIso(endY, endM0, false).end;
  }

  function clampFlexNightsToWindow() {
    ensureDefaultFlexibleRange();
    const spanNights = Math.max(1, drpDiffDays(state.flexWindowStart, state.flexWindowEnd));
    let minN = Math.max(1, Math.min(45, Math.round(Number(state.flexMinNights || 6))));
    let maxN = Math.max(1, Math.min(45, Math.round(Number(state.flexMaxNights || 8))));
    if (minN > spanNights) minN = spanNights;
    if (maxN < minN) maxN = minN;
    state.flexMinNights = minN;
    state.flexMaxNights = maxN;
  }

  function formatFlexibleWindowLabel(startIso, endIso, isHe) {
    if (!drpIsIso(startIso) || !drpIsIso(endIso)) {
      return isHe ? 'בחרו טווח חודשים או תאריכים' : 'Pick months or date range';
    }
    const sDt = drpParseUtc(startIso);
    const eDt = drpParseUtc(endIso);
    if (!sDt || !eDt) return `${startIso} – ${endIso}`;
    const sy = sDt.getUTCFullYear();
    const sm = sDt.getUTCMonth();
    const sd = sDt.getUTCDate();
    const ey = eDt.getUTCFullYear();
    const em = eDt.getUTCMonth();
    const ed = eDt.getUTCDate();
    const todayIso = drpGetTodayIso();
    const endMonthLastDay = new Date(Date.UTC(ey, em + 1, 0)).getUTCDate();
    const isStartBoundary = sd === 1 || startIso === todayIso;
    const isEndBoundary = ed === endMonthLastDay;
    const monthsShort = isHe ? SHORT_MONTHS_HE : SHORT_MONTHS_EN;

    if (isStartBoundary && isEndBoundary) {
      if (sy === ey && sm === em) {
        return drpFormatMonthTitle(sy, sm, isHe);
      }
      if (sy === ey) {
        return `${monthsShort[sm]} – ${monthsShort[em]} ${sy}`;
      }
      return `${monthsShort[sm]} ${sy} – ${monthsShort[em]} ${ey}`;
    }
    const sTxt = isHe ? `${sd} ${SHORT_MONTHS_HE_WITH_BET[sm]}` : `${sd} ${SHORT_MONTHS_EN[sm]}`;
    const eTxt = isHe ? `${ed} ${SHORT_MONTHS_HE_WITH_BET[em]}` : `${ed} ${SHORT_MONTHS_EN[em]}`;
    return sy === ey ? `${sTxt} – ${eTxt} ${sy}` : `${sTxt} ${sy} – ${eTxt} ${ey}`;
  }

  function formatFlexibleWindowFullSummary(startIso, endIso, isHe) {
    if (!drpIsIso(startIso) || !drpIsIso(endIso) || endIso <= startIso) {
      return isHe ? 'בחרו חודש התחלה וחודש סיום' : 'Pick start and end months';
    }
    const sDt = drpParseUtc(startIso);
    const eDt = drpParseUtc(endIso);
    const spanDays = drpDiffDays(startIso, endIso) + 1;
    if (!sDt || !eDt) return `${startIso} – ${endIso}`;
    const sTxt = isHe
      ? `${sDt.getUTCDate()} ${SHORT_MONTHS_HE_WITH_BET[sDt.getUTCMonth()]}`
      : `${sDt.getUTCDate()} ${SHORT_MONTHS_EN[sDt.getUTCMonth()]}`;
    const eTxt = isHe
      ? `${eDt.getUTCDate()} ${SHORT_MONTHS_HE_WITH_BET[eDt.getUTCMonth()]}`
      : `${eDt.getUTCDate()} ${SHORT_MONTHS_EN[eDt.getUTCMonth()]}`;
    const yrPart = sDt.getUTCFullYear() === eDt.getUTCFullYear()
      ? `${eDt.getUTCFullYear()}`
      : `${sDt.getUTCFullYear()}–${eDt.getUTCFullYear()}`;
    const daysTxt = isHe ? `${spanDays} ימים` : `${spanDays} days`;
    return sDt.getUTCFullYear() === eDt.getUTCFullYear()
      ? `${sTxt} – ${eTxt} ${yrPart} · ${daysTxt}`
      : `${sTxt} ${sDt.getUTCFullYear()} – ${eTxt} ${eDt.getUTCFullYear()} · ${daysTxt}`;
  }

  function syncFlexibleRangeControlsUi() {
    ensureDefaultFlexibleRange();
    clampFlexNightsToWindow();
    const isHe = state.locale === 'he';
    const uiMode = getUiDateMode();
    const isSpecRoundTrip = uiMode === 'SPECIFIC_DATES';
    const isFlex = isSpecRoundTrip && state.dateWindowMode === 'FLEXIBLE_RANGE';

    const dwModeWrap = document.getElementById('controls-date-window-mode');
    if (dwModeWrap) {
      dwModeWrap.hidden = !isSpecRoundTrip;
      dwModeWrap.style.display = isSpecRoundTrip ? 'grid' : 'none';
    }
    document.querySelectorAll('#controls-date-window-mode .dw-mode-btn').forEach((btn) => {
      const m = String(btn.getAttribute('data-dw-mode') || '').toUpperCase();
      const active = m === (state.dateWindowMode === 'FLEXIBLE_RANGE' ? 'FLEXIBLE_RANGE' : 'EXACT');
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });

    const cSpec = document.getElementById('controls-specific-dates');
    if (cSpec) {
      cSpec.classList.toggle('is-flexible-mode', isFlex);
    }
    const cFlex = document.getElementById('controls-flexible-range');
    if (cFlex) {
      cFlex.hidden = !isFlex;
    }
    const cDateFlex = document.getElementById('controls-date-flex-drawer');
    if (cDateFlex) {
      cDateFlex.style.display = isSpecRoundTrip && !isFlex ? 'flex' : 'none';
    }

    const dispEl = document.getElementById('flex-window-display');
    const daysPillEl = document.getElementById('flex-window-days-pill');
    const triggerBtn = document.getElementById('btn-flex-window-trigger');
    const spanDays =
      drpIsIso(state.flexWindowStart) && drpIsIso(state.flexWindowEnd) && state.flexWindowEnd >= state.flexWindowStart
        ? drpDiffDays(state.flexWindowStart, state.flexWindowEnd) + 1
        : 0;
    if (dispEl) {
      dispEl.textContent = formatFlexibleWindowLabel(state.flexWindowStart, state.flexWindowEnd, isHe);
    }
    if (daysPillEl) {
      if (spanDays > 0) {
        daysPillEl.textContent = isHe ? `${spanDays} ימים` : `${spanDays} days`;
        daysPillEl.hidden = false;
      } else {
        daysPillEl.textContent = '';
        daysPillEl.hidden = true;
      }
    }
    if (triggerBtn) {
      triggerBtn.classList.toggle('is-active', Boolean(state.isDateRangePickerOpen && isFlex));
      triggerBtn.setAttribute('aria-expanded', state.isDateRangePickerOpen && isFlex ? 'true' : 'false');
      triggerBtn.title = formatFlexibleWindowFullSummary(state.flexWindowStart, state.flexWindowEnd, isHe);
    }

    document.querySelectorAll('#flex-duration-presets .flex-dur-pill').forEach((btn) => {
      const k = String(btn.getAttribute('data-flex-dur') || '').toUpperCase();
      const active = k === String(state.flexDurationPreset || 'WEEK').toUpperCase();
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });

    const customRow = document.getElementById('flex-custom-nights-row');
    if (customRow) {
      customRow.hidden = state.flexDurationPreset !== 'CUSTOM';
    }
    const minValEl = document.getElementById('flex-min-nights-val');
    const maxValEl = document.getElementById('flex-max-nights-val');
    if (minValEl) minValEl.textContent = String(state.flexMinNights);
    if (maxValEl) maxValEl.textContent = String(state.flexMaxNights);
    const spanNights = Math.max(1, drpDiffDays(state.flexWindowStart, state.flexWindowEnd));
    const btnMinDec = document.getElementById('btn-flex-min-dec');
    const btnMinInc = document.getElementById('btn-flex-min-inc');
    const btnMaxDec = document.getElementById('btn-flex-max-dec');
    const btnMaxInc = document.getElementById('btn-flex-max-inc');
    if (btnMinDec) btnMinDec.disabled = state.flexMinNights <= 1;
    if (btnMinInc) btnMinInc.disabled = state.flexMinNights >= Math.min(45, spanNights);
    if (btnMaxDec) btnMaxDec.disabled = state.flexMaxNights <= state.flexMinNights;
    if (btnMaxInc) btnMaxInc.disabled = state.flexMaxNights >= 45;
  }

  function setDateWindowMode(mode, _opts) {
    const norm = String(mode || '').trim().toUpperCase() === 'FLEXIBLE_RANGE' ? 'FLEXIBLE_RANGE' : 'EXACT';
    if (state.isDateRangePickerOpen && norm !== state.dateWindowMode) {
      closeDateRangePicker({ restoreFocus: false });
    }
    state.dateWindowMode = norm;
    if (norm === 'FLEXIBLE_RANGE') {
      ensureDefaultFlexibleRange();
      clampFlexNightsToWindow();
    }
    syncFlexibleRangeControlsUi();
    syncSearchFiltersSummary();
    syncSearchDirtyState();
  }

  function setFlexDurationPreset(preset) {
    const key = String(preset || 'WEEK').trim().toUpperCase();
    if (key !== 'SHORT' && key !== 'WEEK' && key !== 'TWO_WEEKS' && key !== 'CUSTOM') return;
    state.flexDurationPreset = key;
    if (FLEX_DURATION_PRESETS[key]) {
      state.flexMinNights = FLEX_DURATION_PRESETS[key][0];
      state.flexMaxNights = FLEX_DURATION_PRESETS[key][1];
    }
    clampFlexNightsToWindow();
    syncFlexibleRangeControlsUi();
    syncSearchDirtyState();
  }

  function adjustFlexCustomNights(which, delta) {
    ensureDefaultFlexibleRange();
    const spanNights = Math.max(1, drpDiffDays(state.flexWindowStart, state.flexWindowEnd));
    state.flexDurationPreset = 'CUSTOM';
    if (which === 'min') {
      const nextMin = Math.max(1, Math.min(Math.min(45, spanNights), Number(state.flexMinNights || 6) + delta));
      state.flexMinNights = nextMin;
      if (state.flexMaxNights < nextMin) state.flexMaxNights = nextMin;
    } else {
      const nextMax = Math.max(state.flexMinNights, Math.min(45, Number(state.flexMaxNights || 8) + delta));
      state.flexMaxNights = nextMax;
    }
    clampFlexNightsToWindow();
    syncFlexibleRangeControlsUi();
    syncSearchDirtyState();
  }

  function syncSmartSearchUi() {
    const preset = state.smartPreset || 'BEST_YEAR_MAXIMIZER';
    const isHolidayTab = !isOneWaySearchMode() && state.dateSelectionMode === 'HOLIDAY_DIRECT_INTENT';
    document.querySelectorAll('#smart-preset-pills .smart-preset-pill').forEach((btn) => {
      const p = String(btn.getAttribute('data-smart-preset') || '').toUpperCase();
      const active = p === preset;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });
    const weekendWrap = document.getElementById('controls-weekend-flex');
    if (weekendWrap) {
      weekendWrap.hidden = preset !== 'WEEKEND_GETAWAY';
    }
    const wf = Math.max(0, Math.min(2, Number(state.weekendFlexDays ?? 1)));
    document.querySelectorAll('#weekend-flex-pills .weekend-flex-pill').forEach((btn) => {
      const v = Number(btn.getAttribute('data-weekend-flex'));
      const active = v === wf;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });
    renderWeekendTimeframePills();
    const holidayWrap = document.getElementById('holiday-picker-wrap');
    if (holidayWrap) {
      holidayWrap.hidden = preset !== 'HOLIDAY_PICKER';
    }
    const cHolidayDur = document.getElementById('controls-holiday-duration');
    if (cHolidayDur) {
      cHolidayDur.style.display = isHolidayTab && preset !== 'WEEKEND_GETAWAY' ? 'flex' : 'none';
    }
    renderWorkplaceHolidayBrief();
  }

  function setSmartPreset(preset, opts) {
    const options = opts || {};
    const raw = String(preset || 'BEST_YEAR_MAXIMIZER').trim().toUpperCase();
    const norm =
      raw === 'WEEKEND_GETAWAY' || raw === 'HOLIDAY_PICKER' || raw === 'BEST_YEAR_MAXIMIZER'
        ? raw
        : 'HOLIDAY_PICKER';
    state.smartPreset = norm;
    const selectEl = document.getElementById('select-direct-holiday');
    if (selectEl) {
      if (norm === 'BEST_YEAR_MAXIMIZER') {
        const bestOpt = Array.from(selectEl.options || []).find((o) => o.value === 'BEST_YEAR_MAXIMIZER');
        if (bestOpt) selectEl.value = 'BEST_YEAR_MAXIMIZER';
      } else if (norm === 'HOLIDAY_PICKER') {
        const requestedCode = String(options.holidayCode || (raw !== 'HOLIDAY_PICKER' ? raw : '')).trim().toUpperCase();
        if (requestedCode) {
          let matchOpt = Array.from(selectEl.options || []).find(
            (o) => String(o.value || '').trim().toUpperCase() === requestedCode
          );
          if (!matchOpt) {
            const meta = (CANONICAL_ROLLING_HOLIDAYS || []).find(
              (h) => String(h.code || '').trim().toUpperCase() === requestedCode
            );
            const dynOpt = document.createElement('option');
            dynOpt.value = requestedCode;
            dynOpt.setAttribute('data-dynamic-holiday', 'true');
            const labelHe = (meta && meta.nameHe) || requestedCode;
            const labelEn = (meta && meta.nameEn) || requestedCode;
            dynOpt.setAttribute('data-he', labelHe);
            dynOpt.setAttribute('data-en', labelEn);
            dynOpt.textContent = state.locale === 'he' ? labelHe : labelEn;
            selectEl.appendChild(dynOpt);
            matchOpt = dynOpt;
          }
          if (matchOpt) {
            selectEl.value = matchOpt.value;
            state.userSelectedHoliday = true;
          }
        } else if (selectEl.value === 'BEST_YEAR_MAXIMIZER') {
          const firstReal = Array.from(selectEl.options || []).find(
            (o) => o.value && o.value !== 'BEST_YEAR_MAXIMIZER' && o.value !== 'WEEKEND_GETAWAY'
          );
          if (firstReal) {
            selectEl.value = firstReal.value;
          }
        }
      }
    }
    syncSmartSearchUi();
    syncSearchFiltersSummary();
    syncSearchDirtyState();
  }

  function renderWeekendTimeframePills() {
    const container = document.getElementById('weekend-timeframe-pills');
    if (!container) return;
    const isHe = state.locale === 'he';
    const refIso = (typeof getAsOfOverrideIso === 'function' && getAsOfOverrideIso()) || drpGetTodayIso();
    const refParts = parseIsoParts(refIso) || { y: 2026, m: 12, d: 1 };
    const activeTf = normalizeWeekendTimeframeValue(state.weekendTimeframe);
    const monthsShort = isHe ? SHORT_MONTHS_HE : SHORT_MONTHS_EN;

    const items = [
      { value: '', label: isHe ? 'כל השנה' : 'All year' },
      { value: 'NEXT_30_DAYS', label: isHe ? 'חודש קרוב' : 'Next 30d' }
    ];
    for (let i = 0; i < 12; i += 1) {
      const totalM = refParts.y * 12 + (refParts.m - 1) + i;
      const my = Math.floor(totalM / 12);
      const mm = totalM % 12;
      const ymStr = `${my}-${String(mm + 1).padStart(2, '0')}`;
      const baseMon = monthsShort[mm] || String(mm + 1);
      const showYr = my !== refParts.y && mm === 0;
      const lbl = showYr ? `${baseMon} '${String(my).slice(-2)}` : baseMon;
      items.push({ value: ymStr, label: lbl });
    }

    container.innerHTML = items
      .map((item) => {
        const isAct = (item.value === '' && activeTf === null) || (item.value !== '' && item.value === activeTf);
        return `<button type="button" class="weekend-timeframe-pill${isAct ? ' active' : ''}" data-weekend-timeframe="${escapeHtml(item.value)}" role="radio" aria-checked="${isAct ? 'true' : 'false'}">${escapeHtml(item.label)}</button>`;
      })
      .join('');
  }

  function setWeekendTimeframe(tf) {
    state.weekendTimeframe = normalizeWeekendTimeframeValue(tf);
    syncSmartSearchUi();
    syncSearchDirtyState();
  }

  function setWeekendFlexDays(flex, _opts) {
    const parsed = Number(flex);
    const clamped = Number.isFinite(parsed) ? Math.max(0, Math.min(2, Math.round(parsed))) : 1;
    state.weekendFlexDays = clamped;
    syncSmartSearchUi();
    syncSearchDirtyState();
  }

  function syncDateRangeTriggers() {
    const isHe = state.locale === 'he';
    const depInput = document.getElementById('input-dep-date');
    const retInput = document.getElementById('input-ret-date');
    const depBtn = document.getElementById('btn-dep-date-trigger');
    const retBtn = document.getElementById('btn-ret-date-trigger');
    const depDisp = document.getElementById('dep-date-display');
    const retDisp = document.getElementById('ret-date-display');
    const nightsPill = document.getElementById('dates-nights-pill');
    const owBtn = document.getElementById('btn-ow-date-window-trigger');
    const owDisp = document.getElementById('ow-date-window-display');
    const isOw = isOneWaySearchMode();

    const depIso = state.isDateRangePickerOpen
      ? (state.dateRangeDraftDep || '')
      : ((depInput && depInput.value) || '');
    const retIso = state.isDateRangePickerOpen
      ? (state.dateRangeDraftRet || '')
      : ((retInput && retInput.value) || '');

    if (isOw) {
      const flex = normalizeOneWayFlexDays(state.oneWayFlexDays);
      const hoverTargetOw =
        state.isDateRangePickerOpen && drpIsIso(state.dateRangeHoverIso)
          ? state.dateRangeHoverIso
          : '';
      const baseTargetOw =
        (drpIsIso(state.oneWayTargetDate) && state.oneWayTargetDate) ||
        (drpIsIso(depIso) && drpIsIso(retIso) && retIso >= depIso
          ? addDaysIso(depIso, Math.floor(drpDiffDays(depIso, retIso) / 2))
          : depIso);
      const previewWin = hoverTargetOw
        ? computeOneWayWindowFromTarget(hoverTargetOw, flex)
        : null;
      const shownTargetOw = previewWin ? previewWin.target : baseTargetOw;
      const shownDepOw = previewWin ? previewWin.dep : depIso;
      const shownRetOw = previewWin
        ? previewWin.ret
        : (drpIsIso(retIso) && retIso >= depIso ? retIso : depIso);
      if (owDisp) {
        owDisp.textContent = formatOneWayTriggerLabel(shownDepOw, shownRetOw, isHe, shownTargetOw, flex);
      }
      if (owBtn) {
        owBtn.classList.toggle('is-active', Boolean(state.isDateRangePickerOpen));
        owBtn.classList.toggle('is-empty', !drpIsIso(shownTargetOw));
        owBtn.setAttribute('aria-expanded', state.isDateRangePickerOpen ? 'true' : 'false');
        owBtn.title = drpIsIso(shownTargetOw)
          ? (shownRetOw && shownRetOw !== shownDepOw
            ? `${drpFormatFullDate(shownTargetOw, isHe)} (${drpFormatFullDate(shownDepOw, isHe)} – ${drpFormatFullDate(shownRetOw, isHe)})`
            : drpFormatFullDate(shownTargetOw, isHe))
          : '';
      }
      syncOneWayFlexButtons();
      if (nightsPill) {
        nightsPill.textContent = '';
        nightsPill.hidden = true;
      }
      syncSearchDirtyState();
      return;
    }

    if (isFlexibleRangeMode()) {
      syncFlexibleRangeControlsUi();
      syncSearchDirtyState();
      return;
    }

    if (depDisp) {
      depDisp.textContent = drpFormatTriggerDate(depIso, isHe);
    }
    if (retDisp) {
      retDisp.textContent = retIso
        ? drpFormatTriggerDate(retIso, isHe)
        : (state.isDateRangePickerOpen && state.dateRangeActiveField === 'ret'
          ? (isHe ? 'בחרו חזרה...' : 'Pick return...')
          : drpFormatTriggerDate('', isHe));
    }
    if (depBtn) {
      depBtn.classList.toggle('is-active', Boolean(state.isDateRangePickerOpen && state.dateRangeActiveField === 'dep'));
      depBtn.classList.toggle('is-empty', !drpIsIso(depIso));
      depBtn.setAttribute('aria-expanded', state.isDateRangePickerOpen && state.dateRangeActiveField === 'dep' ? 'true' : 'false');
      depBtn.title = depIso ? drpFormatFullDate(depIso, isHe) : '';
    }
    if (retBtn) {
      retBtn.classList.toggle('is-active', Boolean(state.isDateRangePickerOpen && state.dateRangeActiveField === 'ret'));
      retBtn.classList.toggle('is-empty', !drpIsIso(retIso));
      retBtn.setAttribute('aria-expanded', state.isDateRangePickerOpen && state.dateRangeActiveField === 'ret' ? 'true' : 'false');
      retBtn.title = retIso ? drpFormatFullDate(retIso, isHe) : '';
    }
    if (nightsPill) {
      const previewEnd =
        state.isDateRangePickerOpen &&
        state.dateRangeActiveField === 'ret' &&
        drpIsIso(depIso) &&
        drpIsIso(state.dateRangeHoverIso) &&
        state.dateRangeHoverIso > depIso
          ? state.dateRangeHoverIso
          : retIso;
      const nights = drpIsIso(depIso) && drpIsIso(previewEnd) && previewEnd > depIso
        ? drpDiffDays(depIso, previewEnd)
        : 0;
      if (nights > 0) {
        nightsPill.textContent = `🌙 ${drpFormatNights(nights, isHe)}`;
        nightsPill.hidden = false;
      } else {
        nightsPill.textContent = '';
        nightsPill.hidden = true;
      }
    }
    syncSearchDirtyState();
  }

  function positionDateRangePopover() {
    const pop = document.getElementById('date-range-popover');
    const anchorEl = document.getElementById('controls-specific-dates');
    if (!pop || !anchorEl || !state.isDateRangePickerOpen) return;
    const anchor = anchorEl.getBoundingClientRect();
    const vw = document.documentElement.clientWidth || window.innerWidth || 1024;
    const vh = document.documentElement.clientHeight || window.innerHeight || 768;
    const isRtl = document.documentElement.getAttribute('dir') === 'rtl';
    const wide = drpIsDesktopWide();
    const popRect = pop.getBoundingClientRect();
    const popW = popRect.width > 40 ? popRect.width : (wide ? Math.min(588, vw - 24) : Math.min(358, vw - 20));
    const popH = popRect.height > 40 ? popRect.height : 360;

    let inlineStart;
    if (!wide) {
      inlineStart = Math.max(10, Math.round((vw - popW) / 2));
    } else {
      const rawStart = isRtl ? (vw - anchor.right) : anchor.left;
      inlineStart = Math.max(12, Math.min(vw - popW - 12, Math.round(rawStart)));
    }

    const bottomSafe = vw < 1024 ? 74 : 12;
    let topPos = Math.round(anchor.bottom + 8);
    if (topPos + popH > vh - bottomSafe) {
      const abovePos = Math.round(anchor.top - popH - 8);
      if (abovePos >= 12) {
        topPos = abovePos;
      } else {
        topPos = Math.max(12, Math.round(vh - popH - bottomSafe));
      }
    }

    pop.style.insetInlineStart = `${inlineStart}px`;
    pop.style.insetInlineEnd = 'auto';
    pop.style.top = `${topPos}px`;
  }

  function renderDateRangeMonthHtml(year, month0, ctx) {
    const {
      isHe,
      todayIso,
      depIso,
      retIso,
      previewEnd,
      activeField,
      isOneWay,
      owTargetIso,
      owHoverTargetIso,
      owFlexStart,
      owFlexEnd
    } = ctx;
    const title = drpFormatMonthTitle(year, month0, isHe);
    const daysHdr = isHe ? DRP_DAYS_HE : DRP_DAYS_EN;
    const firstDow = new Date(Date.UTC(year, month0, 1)).getUTCDay();
    const daysInMonth = new Date(Date.UTC(year, month0 + 1, 0)).getUTCDate();

    const activeEnd = previewEnd || retIso;
    const hasRange = !isOneWay && Boolean(drpIsIso(depIso) && drpIsIso(activeEnd) && activeEnd > depIso);
    const owEffTarget = isOneWay ? (owHoverTargetIso || owTargetIso || '') : '';
    const owIsPreview = Boolean(isOneWay && owHoverTargetIso);

    let cellsHtml = '';
    for (let i = 0; i < firstDow; i += 1) {
      cellsHtml += '<div class="drp-cell" aria-hidden="true"></div>';
    }
    for (let day = 1; day <= daysInMonth; day += 1) {
      const iso = drpToIso(year, month0, day);
      const dow = (firstDow + day - 1) % 7;
      const isPast = iso < todayIso;
      const isDisabled = isPast;
      const isStart = isOneWay
        ? (!owIsPreview && drpIsIso(owTargetIso) && iso === owTargetIso)
        : (drpIsIso(depIso) && iso === depIso);
      const isOwHoverTarget = Boolean(owIsPreview && iso === owHoverTargetIso);
      const isOwFlexDay = Boolean(
        isOneWay &&
        !isDisabled &&
        drpIsIso(owFlexStart) &&
        drpIsIso(owFlexEnd) &&
        iso >= owFlexStart &&
        iso <= owFlexEnd &&
        iso !== owEffTarget
      );
      const isEnd = !isOneWay && !previewEnd && drpIsIso(retIso) && iso === retIso;
      const isHoverEnd = Boolean(!isOneWay && previewEnd && iso === previewEnd);
      const inRange = hasRange && iso > depIso && iso < activeEnd;
      const isBeforeDep = Boolean(
        !isOneWay && !isDisabled && activeField === 'ret' && drpIsIso(depIso) && iso < depIso
      );

      let cellCls = 'drp-cell';
      if (hasRange) {
        if (isStart) cellCls += ' band-start';
        else if (isEnd || isHoverEnd) cellCls += ' band-end';
        else if (inRange) cellCls += ' band-mid';
      }

      let btnCls = 'drp-day';
      if (isStart) {
        btnCls += ' is-start';
        if (!isOneWay && activeField === 'ret') btnCls += ' is-dep-anchor';
      } else if (isOwHoverTarget) {
        btnCls += ' is-ow-hover-target';
      } else if (isOwFlexDay) {
        btnCls += owIsPreview ? ' is-ow-flex-preview' : ' is-ow-flex-day';
      } else if (isEnd) {
        btnCls += ' is-end';
      } else if (isHoverEnd) {
        btnCls += ' is-hover-end';
      } else if (inRange) {
        btnCls += previewEnd ? ' is-range-preview' : ' is-in-range';
      }
      if (iso === todayIso) btnCls += ' is-today';
      if (dow === 6) btnCls += ' is-shabbat';
      if (isBeforeDep) btnCls += ' is-before-dep';

      let tip = '';
      if (isOneWay) {
        if (isStart || isOwHoverTarget) {
          tip = isHe ? 'תאריך הטיסה שנבחר' : 'Selected flight date';
        } else if (isOwFlexDay) {
          tip = isHe ? 'בתוך טווח הגמישות' : 'Within flexibility range';
        }
      } else if (isStart) {
        tip = isHe ? 'תאריך יציאה' : 'Departure date';
      } else if (isHoverEnd || isEnd) {
        const n = drpIsIso(depIso) ? drpDiffDays(depIso, iso) : 0;
        tip = n > 0 ? drpFormatNights(n, isHe) : '';
      } else if (isBeforeDep) {
        tip = isHe ? 'בחירה כיציאה חדשה' : 'Set as new departure';
      }

      const ariaLabel = `${drpFormatFullDate(iso, isHe)}${tip ? ` — ${tip}` : ''}`;
      cellsHtml += `<div class="${cellCls}"><button type="button" class="${btnCls}" data-drp-iso="${iso}"${isDisabled ? ' disabled' : ''} aria-label="${escapeHtml(ariaLabel)}"${tip ? ` title="${escapeHtml(tip)}"` : ''}>${day}</button></div>`;
    }

    const weekdaysHtml = daysHdr
      .map((label, idx) => `<div class="drp-weekday${idx === 6 ? ' is-shabbat' : ''}">${label}</div>`)
      .join('');

    return `
      <div class="drp-month">
        <div class="drp-month-title">${escapeHtml(title)}</div>
        <div class="drp-weekdays" aria-hidden="true">${weekdaysHtml}</div>
        <div class="drp-days-grid">${cellsHtml}</div>
      </div>
    `;
  }

  function drpComputeStepAndFooter(isHe, activeField, depIso, retIso, previewEnd) {
    if (isOneWaySearchMode()) {
      const flex = normalizeOneWayFlexDays(state.oneWayFlexDays);
      const flexTag = formatOneWayFlexTag(flex, isHe);
      const hoverTarget = drpIsIso(state.dateRangeHoverIso) ? state.dateRangeHoverIso : '';
      const baseTarget =
        (drpIsIso(state.oneWayTargetDate) && state.oneWayTargetDate) ||
        (drpIsIso(depIso) && drpIsIso(retIso) && retIso >= depIso
          ? addDaysIso(depIso, Math.floor(drpDiffDays(depIso, retIso) / 2))
          : depIso);
      const effTarget = hoverTarget || baseTarget;
      const win = drpIsIso(effTarget)
        ? computeOneWayWindowFromTarget(effTarget, flex)
        : null;
      const stepText =
        flex === 0
          ? (isHe ? 'בחרו תאריך לטיסה (תאריך מדויק)' : 'Pick your flight date (exact date)')
          : (isHe
            ? `בחרו תאריך לטיסה · נבדוק גם ${flexTag} סביבו`
            : `Pick your flight date · we'll also check ${flexTag} around it`);
      const isDurationPill = Boolean(hoverTarget);
      let footerSummary = '';
      if (win && drpIsIso(win.target)) {
        if (flex > 0 && win.ret > win.dep) {
          const shortWin = formatOneWayShortWindow(win.dep, win.ret, isHe);
          footerSummary = `${drpFormatFullDate(win.target, isHe)} · ${flexTag} (${shortWin})`;
        } else {
          footerSummary = isHe
            ? `${drpFormatFullDate(win.target, true)} · תאריך מדויק`
            : `${drpFormatFullDate(win.target, false)} · Exact date`;
        }
      } else {
        footerSummary = isHe ? 'בחרו יום לטיסה' : 'Pick a flight day';
      }
      return { stepText, isDurationPill, footerSummary };
    }

    const previewNights = previewEnd
      ? drpDiffDays(depIso, previewEnd)
      : (drpIsIso(depIso) && drpIsIso(retIso) && retIso > depIso ? drpDiffDays(depIso, retIso) : 0);

    let stepText = '';
    let isDurationPill = false;
    if (activeField === 'dep') {
      stepText = isHe ? 'שלב 1/2 · בחרו תאריך יציאה' : 'Step 1/2 · Pick departure date';
    } else if (previewEnd && previewNights > 0) {
      stepText = isHe
        ? `משך החופשה: ${drpFormatNights(previewNights, true)}`
        : `Trip length: ${drpFormatNights(previewNights, false)}`;
      isDurationPill = true;
    } else if (previewNights > 0) {
      stepText = isHe
        ? `בחרו חזרה · כרגע ${drpFormatNights(previewNights, true)}`
        : `Pick return · currently ${drpFormatNights(previewNights, false)}`;
      isDurationPill = true;
    } else {
      stepText = isHe ? 'שלב 2/2 · בחרו חזרה (היציאה מסומנת)' : 'Step 2/2 · Pick return (departure marked)';
    }

    const arrowBetween = isHe ? '←' : '→';
    const shownEnd = previewEnd || (drpIsIso(retIso) && (!drpIsIso(depIso) || retIso > depIso) ? retIso : '');
    let footerSummary = '';
    if (drpIsIso(depIso) && drpIsIso(shownEnd) && shownEnd > depIso) {
      const n = drpDiffDays(depIso, shownEnd);
      footerSummary = `${drpFormatFullDate(depIso, isHe)} ${arrowBetween} ${drpFormatFullDate(shownEnd, isHe)} · ${drpFormatNights(n, isHe)}`;
    } else if (drpIsIso(depIso)) {
      footerSummary = isHe
        ? `יציאה: ${drpFormatFullDate(depIso, true)} · בחרו תאריך חזרה`
        : `Departure: ${drpFormatFullDate(depIso, false)} · Pick return date`;
    } else {
      footerSummary = isHe ? 'בחרו תאריך יציאה להתחלה' : 'Pick a departure date to start';
    }

    return { stepText, isDurationPill, footerSummary };
  }

  function updateDateRangeHoverUi() {
    const pop = document.getElementById('date-range-popover');
    if (!pop || !state.isDateRangePickerOpen) return;
    const isHe = state.locale === 'he';
    const depIso = state.dateRangeDraftDep || '';
    const retIso = state.dateRangeDraftRet || '';
    const activeField = state.dateRangeActiveField === 'ret' ? 'ret' : 'dep';
    const isOw = isOneWaySearchMode();
    if (isFlexibleRangeMode() && state.flexWindowGranularity !== 'EXACT_DATES') {
      return;
    }

    if (isOw) {
      const flex = normalizeOneWayFlexDays(state.oneWayFlexDays);
      const owTargetIso =
        (drpIsIso(state.oneWayTargetDate) && state.oneWayTargetDate) ||
        (drpIsIso(depIso) && drpIsIso(retIso) && retIso >= depIso
          ? addDaysIso(depIso, Math.floor(drpDiffDays(depIso, retIso) / 2))
          : depIso);
      const owHoverTargetIso = drpIsIso(state.dateRangeHoverIso) ? state.dateRangeHoverIso : '';
      const owIsPreview = Boolean(owHoverTargetIso);
      const effTarget = owHoverTargetIso || owTargetIso;
      const win = drpIsIso(effTarget) ? computeOneWayWindowFromTarget(effTarget, flex) : null;
      const flexStart = win ? win.dep : '';
      const flexEnd = win ? win.ret : '';

      pop.querySelectorAll('button[data-drp-iso]').forEach((btn) => {
        const iso = btn.getAttribute('data-drp-iso') || '';
        const isDisabled = Boolean(btn.disabled);
        const isStart = !owIsPreview && drpIsIso(owTargetIso) && iso === owTargetIso;
        const isHoverTarget = Boolean(owIsPreview && iso === owHoverTargetIso);
        const isFlexDay = Boolean(
          !isDisabled &&
          drpIsIso(flexStart) &&
          drpIsIso(flexEnd) &&
          iso >= flexStart &&
          iso <= flexEnd &&
          iso !== effTarget
        );
        btn.classList.toggle('is-start', isStart);
        btn.classList.toggle('is-ow-hover-target', isHoverTarget);
        btn.classList.toggle('is-ow-flex-day', Boolean(isFlexDay && !owIsPreview));
        btn.classList.toggle('is-ow-flex-preview', Boolean(isFlexDay && owIsPreview));
      });

      const { stepText, isDurationPill, footerSummary } = drpComputeStepAndFooter(
        isHe,
        activeField,
        depIso,
        retIso,
        null
      );
      const pillEl = document.getElementById('drp-step-pill');
      if (pillEl) {
        pillEl.textContent = stepText;
        pillEl.classList.toggle('is-duration', isDurationPill);
      }
      const footerEl = document.getElementById('drp-footer-summary');
      if (footerEl) {
        footerEl.textContent = footerSummary;
      }
      syncDateRangeTriggers();
      return;
    }

    const previewEnd =
      activeField === 'ret' &&
      drpIsIso(depIso) &&
      drpIsIso(state.dateRangeHoverIso) &&
      state.dateRangeHoverIso > depIso
        ? state.dateRangeHoverIso
        : null;
    const activeEnd = previewEnd || retIso;
    const hasRange = Boolean(drpIsIso(depIso) && drpIsIso(activeEnd) && activeEnd > depIso);

    pop.querySelectorAll('button[data-drp-iso]').forEach((btn) => {
      const iso = btn.getAttribute('data-drp-iso') || '';
      const cell = btn.parentElement;
      const isStart = drpIsIso(depIso) && iso === depIso;
      const isEnd = !previewEnd && drpIsIso(retIso) && iso === retIso;
      const isHoverEnd = Boolean(previewEnd && iso === previewEnd);
      const inRange = hasRange && iso > depIso && iso < activeEnd;

      if (cell) {
        cell.classList.toggle('band-start', Boolean(hasRange && isStart));
        cell.classList.toggle('band-end', Boolean(hasRange && (isEnd || isHoverEnd)));
        cell.classList.toggle('band-mid', Boolean(hasRange && inRange));
      }
      btn.classList.toggle('is-end', isEnd);
      btn.classList.toggle('is-hover-end', isHoverEnd);
      btn.classList.toggle('is-range-preview', Boolean(inRange && previewEnd));
      btn.classList.toggle('is-in-range', Boolean(inRange && !previewEnd));
      if (isHoverEnd && drpIsIso(depIso)) {
        const n = drpDiffDays(depIso, iso);
        if (n > 0) btn.title = drpFormatNights(n, isHe);
      }
    });

    const { stepText, isDurationPill, footerSummary } = drpComputeStepAndFooter(
      isHe,
      activeField,
      depIso,
      retIso,
      previewEnd
    );
    const pillEl = document.getElementById('drp-step-pill');
    if (pillEl) {
      pillEl.textContent = stepText;
      pillEl.classList.toggle('is-duration', isDurationPill);
    }
    const footerEl = document.getElementById('drp-footer-summary');
    if (footerEl) {
      footerEl.textContent = footerSummary;
    }
    syncDateRangeTriggers();
  }

  function renderDateRangePopover() {
    const pop = document.getElementById('date-range-popover');
    if (!pop) return;
    if (!state.isDateRangePickerOpen) {
      pop.hidden = true;
      return;
    }

    const isHe = state.locale === 'he';
    const todayIso = drpGetTodayIso();
    const todayDt = drpParseUtc(todayIso) || new Date();
    const minYear = todayDt.getUTCFullYear();
    const minMonth = todayDt.getUTCMonth();
    const maxTotalMonths = minYear * 12 + minMonth + 15;

    if (state.dateRangeViewYear == null || state.dateRangeViewMonth == null) {
      state.dateRangeViewYear = minYear;
      state.dateRangeViewMonth = minMonth;
    }

    const curTotalMonths = state.dateRangeViewYear * 12 + state.dateRangeViewMonth;
    const minTotalMonths = minYear * 12 + minMonth;
    const clampedTotal = Math.max(minTotalMonths, Math.min(maxTotalMonths, curTotalMonths));
    state.dateRangeViewYear = Math.floor(clampedTotal / 12);
    state.dateRangeViewMonth = clampedTotal % 12;

    const depIso = state.dateRangeDraftDep || '';
    const retIso = state.dateRangeDraftRet || '';
    const activeField = state.dateRangeActiveField === 'ret' ? 'ret' : 'dep';
    const isOw = isOneWaySearchMode();
    const isFlex = isFlexibleRangeMode();

    if (isFlex) {
      ensureDefaultFlexibleRange();
      const gran = state.flexWindowGranularity === 'EXACT_DATES' ? 'EXACT_DATES' : 'MONTHS';
      const curStart = drpIsIso(state.dateRangeDraftDep) ? state.dateRangeDraftDep : state.flexWindowStart;
      const curEnd = drpIsIso(state.dateRangeDraftRet) ? state.dateRangeDraftRet : state.flexWindowEnd;
      const flexNotice = isHe ? state.flexPopoverNoticeHe : state.flexPopoverNoticeEn;
      const noticeHtml = flexNotice
        ? `<p class="drp-flex-clamp-note" role="status">${escapeHtml(flexNotice)}</p>`
        : '';
      const modeBarHtml = `
        <div class="drp-flex-mode-bar" role="tablist" aria-label="${isHe ? 'אופן בחירת הטווח' : 'Range picker mode'}">
          <button type="button" class="drp-flex-mode-btn${gran === 'MONTHS' ? ' active' : ''}" data-drp-flex-gran="MONTHS" role="tab" aria-selected="${gran === 'MONTHS' ? 'true' : 'false'}">${isHe ? 'חודשים' : 'Months'}</button>
          <button type="button" class="drp-flex-mode-btn${gran === 'EXACT_DATES' ? ' active' : ''}" data-drp-flex-gran="EXACT_DATES" role="tab" aria-selected="${gran === 'EXACT_DATES' ? 'true' : 'false'}">${isHe ? 'תאריכי גבול מדויקים' : 'Exact boundary dates'}</button>
        </div>
      `;
      const flexSummaryText = formatFlexibleWindowFullSummary(curStart, curEnd, isHe);
      const applyBtnLabel = isHe ? '✓ אישור' : '✓ Apply';

      if (gran === 'MONTHS') {
        const startYm = drpIsIso(curStart) ? curStart.slice(0, 7) : '';
        const endYm = drpIsIso(curEnd) ? curEnd.slice(0, 7) : startYm;
        const monthsShort = isHe ? SHORT_MONTHS_HE : SHORT_MONTHS_EN;
        const monthCells = [];
        for (let i = 0; i < 12; i += 1) {
          const totalM = minYear * 12 + minMonth + i;
          const my = Math.floor(totalM / 12);
          const mm = totalM % 12;
          const ymStr = `${my}-${String(mm + 1).padStart(2, '0')}`;
          const isStart = Boolean(startYm && ymStr === startYm);
          const isEnd = Boolean(endYm && ymStr === endYm);
          const inRange = Boolean(startYm && endYm && ymStr > startYm && ymStr < endYm);
          const cls = [
            'drp-month-pill',
            isStart ? 'is-start' : '',
            isEnd ? 'is-end' : '',
            inRange ? 'is-in-range' : ''
          ]
            .filter(Boolean)
            .join(' ');
          monthCells.push(
            `<button type="button" class="${cls}" data-drp-month-ym="${ymStr}" aria-pressed="${isStart || isEnd || inRange ? 'true' : 'false'}"><span>${escapeHtml(monthsShort[mm])}</span><span class="drp-month-pill-year" dir="ltr">${my}</span></button>`
          );
        }
        const hintStep = state.flexMonthPickAnchor
          ? (isHe ? 'בחרו חודש סיום (עד 6 חודשים)' : 'Pick end month (up to 6 months)')
          : (isHe ? 'בחרו חודש או טווח חודשים (עד 6 חודשים)' : 'Pick a month or month range (up to 6 months)');

        pop.setAttribute('dir', isHe ? 'rtl' : 'ltr');
        pop.setAttribute('aria-label', isHe ? 'בחירת טווח חודשים גמיש' : 'Select flexible month range');
        pop.innerHTML = `
          ${modeBarHtml}
          <div class="drp-header">
            <span class="drp-step-pill" id="drp-step-pill">${escapeHtml(hintStep)}</span>
          </div>
          <div class="drp-month-range-grid">${monthCells.join('')}</div>
          ${noticeHtml}
          <div class="drp-footer">
            <span class="drp-footer-summary" id="drp-footer-summary">${escapeHtml(flexSummaryText)}</span>
            <button type="button" class="drp-footer-close" data-drp-close="1">${applyBtnLabel}</button>
          </div>
        `;
        pop.hidden = false;
        positionDateRangePopover();
        syncFlexibleRangeControlsUi();
        return;
      }

      // EXACT_DATES granularity inside FLEXIBLE_RANGE popover
      const flexPreviewEnd =
        activeField === 'ret' &&
        drpIsIso(curStart) &&
        drpIsIso(state.dateRangeHoverIso) &&
        state.dateRangeHoverIso > curStart
          ? state.dateRangeHoverIso
          : null;
      const prevArrowFlex = isHe ? '→' : '←';
      const nextArrowFlex = isHe ? '←' : '→';
      const prevDisabledFlex = clampedTotal <= minTotalMonths;
      const nextDisabledFlex = clampedTotal >= maxTotalMonths;
      const wideFlex = drpIsDesktopWide();
      state.dateRangeLastWide = wideFlex;
      const flexCtx = {
        isHe,
        todayIso,
        depIso: curStart,
        retIso: curEnd,
        previewEnd: flexPreviewEnd,
        activeField,
        isOneWay: false,
        owTargetIso: '',
        owHoverTargetIso: '',
        owFlexStart: '',
        owFlexEnd: ''
      };
      let flexMonthsHtml = renderDateRangeMonthHtml(state.dateRangeViewYear, state.dateRangeViewMonth, flexCtx);
      if (wideFlex) {
        const m2 = (state.dateRangeViewMonth + 1) % 12;
        const y2 = state.dateRangeViewYear + (state.dateRangeViewMonth === 11 ? 1 : 0);
        flexMonthsHtml += renderDateRangeMonthHtml(y2, m2, flexCtx);
      }
      const flexStepTxt =
        activeField === 'ret'
          ? (isHe ? 'בחרו תאריך סיום לחלון (עד 185 יום)' : 'Pick window end date (up to 185 days)')
          : (isHe ? 'בחרו תאריך התחלה לחלון' : 'Pick window start date');
      pop.setAttribute('dir', isHe ? 'rtl' : 'ltr');
      pop.setAttribute('aria-label', isHe ? 'בחירת תאריכי גבול לטווח הגמיש' : 'Select flexible window boundary dates');
      pop.innerHTML = `
        ${modeBarHtml}
        <div class="drp-header">
          <div class="drp-nav-group">
            <button type="button" class="drp-nav-btn" data-drp-nav="prev"${prevDisabledFlex ? ' disabled' : ''} aria-label="${isHe ? 'חודש קודם' : 'Previous month'}">${prevArrowFlex}</button>
            <button type="button" class="drp-nav-btn" data-drp-nav="next"${nextDisabledFlex ? ' disabled' : ''} aria-label="${isHe ? 'חודש הבא' : 'Next month'}">${nextArrowFlex}</button>
          </div>
          <span class="drp-step-pill" id="drp-step-pill">${escapeHtml(flexStepTxt)}</span>
        </div>
        <div class="drp-months-grid">${flexMonthsHtml}</div>
        ${noticeHtml}
        <div class="drp-footer">
          <span class="drp-footer-summary" id="drp-footer-summary">${escapeHtml(flexSummaryText)}</span>
          <button type="button" class="drp-footer-close" data-drp-close="1">${applyBtnLabel}</button>
        </div>
      `;
      pop.hidden = false;
      positionDateRangePopover();
      syncFlexibleRangeControlsUi();
      return;
    }
    const previewEnd =
      !isOw &&
      activeField === 'ret' &&
      drpIsIso(depIso) &&
      drpIsIso(state.dateRangeHoverIso) &&
      state.dateRangeHoverIso > depIso
        ? state.dateRangeHoverIso
        : null;

    let owTargetIso = '';
    let owHoverTargetIso = '';
    let owFlexStart = '';
    let owFlexEnd = '';
    if (isOw) {
      const flex = normalizeOneWayFlexDays(state.oneWayFlexDays);
      owTargetIso =
        (drpIsIso(state.oneWayTargetDate) && state.oneWayTargetDate) ||
        (drpIsIso(depIso) && drpIsIso(retIso) && retIso >= depIso
          ? addDaysIso(depIso, Math.floor(drpDiffDays(depIso, retIso) / 2))
          : depIso);
      owHoverTargetIso = drpIsIso(state.dateRangeHoverIso) ? state.dateRangeHoverIso : '';
      const effTarget = owHoverTargetIso || owTargetIso;
      if (drpIsIso(effTarget)) {
        const win = computeOneWayWindowFromTarget(effTarget, flex);
        owFlexStart = win.dep;
        owFlexEnd = win.ret;
      }
    }

    const { stepText, isDurationPill, footerSummary } = drpComputeStepAndFooter(
      isHe,
      activeField,
      depIso,
      retIso,
      previewEnd
    );

    const prevArrow = isHe ? '→' : '←';
    const nextArrow = isHe ? '←' : '→';
    const prevDisabled = clampedTotal <= minTotalMonths;
    const nextDisabled = clampedTotal >= maxTotalMonths;

    const wide = drpIsDesktopWide();
    state.dateRangeLastWide = wide;
    const ctx = {
      isHe,
      todayIso,
      depIso,
      retIso,
      previewEnd,
      activeField,
      isOneWay: isOw,
      owTargetIso,
      owHoverTargetIso,
      owFlexStart,
      owFlexEnd
    };
    let monthsHtml = renderDateRangeMonthHtml(state.dateRangeViewYear, state.dateRangeViewMonth, ctx);
    if (wide) {
      const m2 = (state.dateRangeViewMonth + 1) % 12;
      const y2 = state.dateRangeViewYear + (state.dateRangeViewMonth === 11 ? 1 : 0);
      monthsHtml += renderDateRangeMonthHtml(y2, m2, ctx);
    }

    pop.setAttribute('dir', isHe ? 'rtl' : 'ltr');
    pop.setAttribute(
      'aria-label',
      isOw
        ? (isHe ? 'בחירת תאריך לטיסה' : 'Select flight date')
        : (isHe ? 'בחירת תאריכי יציאה וחזרה' : 'Select departure and return dates')
    );
    pop.innerHTML = `
      <div class="drp-header">
        <div class="drp-nav-group">
          <button type="button" class="drp-nav-btn" data-drp-nav="prev"${prevDisabled ? ' disabled' : ''} aria-label="${isHe ? 'חודש קודם' : 'Previous month'}">${prevArrow}</button>
          <button type="button" class="drp-nav-btn" data-drp-nav="next"${nextDisabled ? ' disabled' : ''} aria-label="${isHe ? 'חודש הבא' : 'Next month'}">${nextArrow}</button>
        </div>
        <span class="drp-step-pill${isDurationPill ? ' is-duration' : ''}" id="drp-step-pill">${escapeHtml(stepText)}</span>
      </div>
      <div class="drp-months-grid">${monthsHtml}</div>
      <div class="drp-footer">
        <span class="drp-footer-summary" id="drp-footer-summary">${escapeHtml(footerSummary)}</span>
        <button type="button" class="drp-footer-close" data-drp-close="1">${isHe ? 'סגירה' : 'Done'}</button>
      </div>
    `;
    pop.hidden = false;
    positionDateRangePopover();
    syncDateRangeTriggers();
  }

  function openDateRangePicker(field) {
    if (state.isDestPickerOpen) setDestPickerOpen(false);
    const isFlex = isFlexibleRangeMode();
    if (isFlex) {
      ensureDefaultFlexibleRange();
      state.dateRangeDraftDep = state.flexWindowStart;
      state.dateRangeDraftRet = state.flexWindowEnd;
      state.dateRangeActiveField = 'dep';
      state.dateRangeHoverIso = null;
      state.flexMonthPickAnchor = null;
      state.flexPopoverNoticeHe = '';
      state.flexPopoverNoticeEn = '';
      state.isDateRangePickerOpen = true;
      const anchorDt = drpParseUtc(state.flexWindowStart) || drpParseUtc(drpGetTodayIso()) || new Date();
      state.dateRangeViewYear = anchorDt.getUTCFullYear();
      state.dateRangeViewMonth = anchorDt.getUTCMonth();
      renderDateRangePopover();
      return;
    }
    const depInput = document.getElementById('input-dep-date');
    const retInput = document.getElementById('input-ret-date');
    const depIso = depInput && drpIsIso(depInput.value) ? depInput.value : '';
    const retIso = retInput && drpIsIso(retInput.value) ? retInput.value : '';
    const nextField = field === 'ret' ? 'ret' : 'dep';
    const isOw = isOneWaySearchMode();

    state.dateRangeDraftDep = depIso || null;
    state.dateRangeDraftRet = retIso || null;
    state.dateRangeActiveField = isOw ? 'dep' : nextField;
    state.dateRangeHoverIso = null;
    state.isDateRangePickerOpen = true;

    const anchorIso = isOw
      ? (drpIsIso(state.oneWayTargetDate)
        ? state.oneWayTargetDate
        : (drpIsIso(depIso) ? depIso : drpGetTodayIso()))
      : (nextField === 'ret'
        ? (drpIsIso(depIso) ? depIso : (drpIsIso(retIso) ? retIso : drpGetTodayIso()))
        : (drpIsIso(depIso) ? depIso : drpGetTodayIso()));
    const anchorDt = drpParseUtc(anchorIso) || drpParseUtc(drpGetTodayIso()) || new Date();
    state.dateRangeViewYear = anchorDt.getUTCFullYear();
    state.dateRangeViewMonth = anchorDt.getUTCMonth();

    renderDateRangePopover();
  }

  function closeDateRangePicker(opts) {
    if (!state.isDateRangePickerOpen) return;
    const options = opts || {};
    const isFlex = isFlexibleRangeMode();
    if (isFlex) {
      if (drpIsIso(state.dateRangeDraftDep)) {
        let nextStart = state.dateRangeDraftDep;
        let nextEnd =
          drpIsIso(state.dateRangeDraftRet) && state.dateRangeDraftRet > nextStart
            ? state.dateRangeDraftRet
            : addDaysIso(nextStart, Math.max(14, Number(state.flexMaxNights || 8)));
        if (drpDiffDays(nextStart, nextEnd) + 1 > MAX_FLEXIBLE_RANGE_DAYS) {
          nextEnd = addDaysIso(nextStart, MAX_FLEXIBLE_RANGE_DAYS - 1);
        }
        state.flexWindowStart = nextStart;
        state.flexWindowEnd = nextEnd;
        clampFlexNightsToWindow();
      }
      state.isDateRangePickerOpen = false;
      state.dateRangeHoverIso = null;
      state.flexMonthPickAnchor = null;
      const pop = document.getElementById('date-range-popover');
      if (pop) pop.hidden = true;
      syncFlexibleRangeControlsUi();
      syncSearchDirtyState();
      if (options.restoreFocus) {
        const btn = document.getElementById('btn-flex-window-trigger');
        if (btn && typeof btn.focus === 'function') btn.focus();
      }
      return;
    }
    const depInput = document.getElementById('input-dep-date');
    const retInput = document.getElementById('input-ret-date');
    const isOw = isOneWaySearchMode();
    // Ensure return date stays valid if user picked a start date and dismissed before picking end
    if (depInput && retInput && drpIsIso(depInput.value)) {
      if (isOw) {
        if (
          !drpIsIso(retInput.value) ||
          retInput.value < depInput.value ||
          drpDiffDays(depInput.value, retInput.value) + 1 > MAX_ONE_WAY_WINDOW_DAYS
        ) {
          retInput.value = depInput.value;
          retInput.dispatchEvent(new Event('input', { bubbles: true }));
          retInput.dispatchEvent(new Event('change', { bubbles: true }));
        }
        const curTarget = drpIsIso(state.oneWayTargetDate)
          ? state.oneWayTargetDate
          : addDaysIso(depInput.value, Math.floor(drpDiffDays(depInput.value, retInput.value) / 2));
        state.oneWayTargetDate = curTarget;
        state.savedOneWayDates = {
          target: curTarget,
          flex: normalizeOneWayFlexDays(state.oneWayFlexDays),
          dep: depInput.value,
          ret: retInput.value
        };
        persistOneWayUiState();
      } else if (!drpIsIso(retInput.value) || retInput.value <= depInput.value) {
        retInput.value = addDaysIso(depInput.value, 7);
        retInput.dispatchEvent(new Event('input', { bubbles: true }));
        retInput.dispatchEvent(new Event('change', { bubbles: true }));
      }
    }
    state.isDateRangePickerOpen = false;
    state.dateRangeHoverIso = null;
    const pop = document.getElementById('date-range-popover');
    if (pop) pop.hidden = true;
    syncDateRangeTriggers();
    if (options.restoreFocus) {
      const focusId = isOw
        ? 'btn-ow-date-window-trigger'
        : (options.focusField === 'ret' ? 'btn-ret-date-trigger' : 'btn-dep-date-trigger');
      const btn = document.getElementById(focusId);
      if (btn && typeof btn.focus === 'function') btn.focus();
    }
  }

  function initDefaultManualDates() {
    ensureDefaultFlexibleRange();
    if (state.userEditedManualDates) return;
    const refIso = getReferenceToday();
    const depInput = document.getElementById('input-dep-date');
    const retInput = document.getElementById('input-ret-date');
    if (depInput) depInput.value = addDaysIso(refIso, 21);
    if (retInput) retInput.value = addDaysIso(refIso, 28);
    syncDateRangeTriggers();
  }

  function syncHouseholdDisplaySummary() {
    const isHe = state.locale === 'he';
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    const adults = Math.max(1, Number((state.profile && state.profile.adults_count) || 2));
    const kids = Array.isArray(state.profile && state.profile.children)
      ? state.profile.children.length
      : 0;
    const matmidBal = isAuthed
      ? Math.max(0, Math.round(Number((state.profile && state.profile.matmid_points_balance) || 0)))
      : 0;
    const hasFlycard = isAuthed && Boolean(state.profile && state.profile.has_flycard);

    const summaryText = document.getElementById('household-summary-text');
    if (summaryText) {
      const partyIcon = kids === 0 ? '👥' : '👨‍👩‍👧‍👦';
      const aNum = `<span class="num">${escapeHtml(adults)}</span>`;
      const kNum = `<span class="num">${escapeHtml(kids)}</span>`;
      const parts = [
        isHe
          ? `${partyIcon} ${aNum} ${adults === 1 ? 'מבוגר' : 'מבוגרים'}`
          : `${partyIcon} ${aNum} ${adults === 1 ? 'Adult' : 'Adults'}`
      ];
      if (kids > 0) {
        parts.push(isHe ? `${kNum} ${kids === 1 ? 'ילד' : 'ילדים'}` : `${kNum} ${kids === 1 ? 'Child' : 'Children'}`);
      }
      if (matmidBal > 0) {
        const ptsNum = `<span class="num" dir="ltr">${escapeHtml(matmidBal.toLocaleString('en-US'))}</span>`;
        parts.push(isHe ? `🪙 ${ptsNum} נק׳` : `🪙 ${ptsNum} pts`);
      }
      if (hasFlycard) {
        parts.push('💳 FLY CARD');
      }
      summaryText.innerHTML = parts.join(' · ');
    }
  }

  function syncHouseholdMatmidBalance(readFromDomInput) {
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    const matmidInput = document.getElementById('prof-matmid-points');
    const clearBtn = document.getElementById('btn-clear-matmid-points');
    let matmidTotal = 0;
    if (!isAuthed) {
      matmidTotal = 0;
      if (state.profile) {
        state.profile.matmid_points_balance = 0;
        state.profile.has_flycard = false;
        state.profile.flycard_tier = 'NONE';
        state.profile.passenger_loyalty_wallets = [];
      }
      if (matmidInput) {
        matmidInput.value = '0';
        matmidInput.disabled = true;
      }
    } else if (readFromDomInput && matmidInput && !matmidInput.disabled) {
      const rawNum = Number(matmidInput.value || 0);
      matmidTotal = Number.isFinite(rawNum) && rawNum > 0 ? Math.round(rawNum) : 0;
      if (state.profile) {
        state.profile.matmid_points_balance = matmidTotal;
        state.profile.passenger_loyalty_wallets = [];
      }
    } else if (state.profile) {
      const rawNum = Number(state.profile.matmid_points_balance || 0);
      matmidTotal = Number.isFinite(rawNum) && rawNum > 0 ? Math.round(rawNum) : 0;
      state.profile.matmid_points_balance = matmidTotal;
      state.profile.passenger_loyalty_wallets = [];
      if (matmidInput) {
        matmidInput.disabled = false;
        matmidInput.value = String(matmidTotal);
      }
    } else if (matmidInput) {
      const rawNum = Number(matmidInput.value || 0);
      matmidTotal = Number.isFinite(rawNum) && rawNum > 0 ? Math.round(rawNum) : 0;
    }

    if (clearBtn) {
      if (isAuthed && matmidTotal > 0) {
        clearBtn.removeAttribute('hidden');
        clearBtn.style.display = 'inline-flex';
      } else {
        clearBtn.setAttribute('hidden', '');
        clearBtn.style.display = 'none';
      }
    }

    syncHouseholdDisplaySummary();
    return matmidTotal;
  }

  function syncProfileStateFromDom() {
    if (!state.profile) {
      state.profile = createCleanGuestProfile();
    }
    const adultsEl = document.getElementById('prof-adults-count');
    if (adultsEl && adultsEl.value !== '') {
      state.profile.adults_count = Number(adultsEl.value);
    }
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    if (isAuthed) {
      const activeFcBtn = document.querySelector('#profile-flycard-toggle .profile-flycard-opt.is-active');
      if (activeFcBtn) {
        const fcChoice = activeFcBtn.getAttribute('data-flycard-choice') === 'true';
        state.profile.has_flycard = fcChoice;
        if (fcChoice) {
          const curTier = String(state.profile.flycard_tier || '').trim().toUpperCase();
          state.profile.flycard_tier = curTier && curTier !== 'NONE' ? curTier : 'FLY_CARD';
        } else {
          state.profile.flycard_tier = 'NONE';
        }
      }
    } else {
      state.profile.has_flycard = false;
      state.profile.flycard_tier = 'NONE';
    }
    syncHouseholdMatmidBalance(true);
    state.profile.passenger_loyalty_wallets = [];

    document.querySelectorAll('[data-child-age]').forEach((ageEl) => {
      const idx = Number(ageEl.getAttribute('data-child-age'));
      if (state.profile.children && state.profile.children[idx] && ageEl.value !== '') {
        const ageNum = Number(ageEl.value);
        state.profile.children[idx].child_age_years = ageNum;
      }
    });
    document.querySelectorAll('[data-child-fw]').forEach((fwEl) => {
      const idx = Number(fwEl.getAttribute('data-child-fw'));
      if (state.profile.children && state.profile.children[idx]) {
        const val = fwEl.value;
        state.profile.children[idx].framework_type = val === '' ? null : val;
      }
    });
    (state.profile.children || []).forEach((ch) => {
      const ageNum = Number(ch.child_age_years ?? 6);
      ch.child_name = 'ילד/ה';
      ch.birth_date = null;
      if (ageNum < 2) {
        if (ch.passenger_Current_type !== 'INFANT_SEAT') ch.passenger_Current_type = 'INFANT_LAP';
      } else if (ageNum <= 11) {
        ch.passenger_Current_type = 'CHILD';
      } else {
        ch.passenger_Current_type = 'YOUTH';
      }
    });
  }

  function formatAdminIsraelDateTime(isoUtcStr, shortMode) {
    if (!isoUtcStr) return '';
    try {
      const dt = new Date(isoUtcStr);
      if (Number.isNaN(dt.getTime())) return String(isoUtcStr);
      const parts = {};
      new Intl.DateTimeFormat('en-GB', {
        timeZone: 'Asia/Jerusalem',
        year: 'numeric',
        month: '2-digit',
        day: '2-digit',
        hour: '2-digit',
        minute: '2-digit',
        hour12: false
      })
        .formatToParts(dt)
        .forEach((p) => {
          parts[p.type] = p.value;
        });
      const hh = parts.hour === '24' ? '00' : parts.hour;
      if (shortMode) {
        return `${parts.day}/${parts.month} · ${hh}:${parts.minute}`;
      }
      return `${parts.day}/${parts.month}/${parts.year} · ${hh}:${parts.minute}`;
    } catch (_err) {
      return String(isoUtcStr).slice(0, 16).replace('T', ' ');
    }
  }

  function formatAdminSyncAge(ageHours, isHe) {
    if (ageHours === null || ageHours === undefined || !Number.isFinite(Number(ageHours))) {
      return isHe ? 'ללא נתונים' : 'no data';
    }
    const h = Math.max(0, Number(ageHours));
    if (h < 1) {
      return isHe ? 'לפני פחות משעה' : '<1h ago';
    }
    if (h < 48) {
      const roundedH = Math.round(h * 10) / 10;
      return isHe ? `לפני ${roundedH} שעות` : `${roundedH}h ago`;
    }
    const days = Math.round((h / 24) * 10) / 10;
    return isHe ? `לפני ${days} ימים` : `${days}d ago`;
  }

  function applyPublicInventoryFreshness(payload) {
    if (!payload || typeof payload !== 'object') return;
    const hasSyncedKey = Object.prototype.hasOwnProperty.call(payload, 'inventory_last_synced_at');
    const hasStaleKey = Object.prototype.hasOwnProperty.call(payload, 'is_inventory_stale');
    if (!hasSyncedKey && !hasStaleKey) return;
    if (hasSyncedKey) {
      state.inventoryLastSyncedAt = payload.inventory_last_synced_at
        ? String(payload.inventory_last_synced_at).trim()
        : null;
    }
    if (hasStaleKey) {
      state.isInventoryStale =
        typeof payload.is_inventory_stale === 'boolean'
          ? payload.is_inventory_stale
          : Boolean(payload.is_inventory_stale);
    }
    renderInventoryFreshnessBanner();
  }

  function renderInventoryFreshnessBanner() {
    const el = document.getElementById('inventory-freshness-banner');
    if (!el) return;
    const hasRenderableProposals = getRenderableBonusProposals(state.proposals).length > 0;
    if (state.isInventoryStale === null && !state.inventoryLastSyncedAt && !hasRenderableProposals) {
      el.hidden = true;
      el.style.display = 'none';
      return;
    }

    const wasOpen = Boolean(el.querySelector('details.results-info-disclosure[open]'));
    const isHe = state.locale === 'he';
    const isStale = state.isInventoryStale === true;
    const syncedIso = state.inventoryLastSyncedAt ? String(state.inventoryLastSyncedAt) : '';
    const parsedMs = syncedIso ? Date.parse(syncedIso) : NaN;
    const ageHours = Number.isFinite(parsedMs)
      ? Math.max(0, (Date.now() - parsedMs) / 3600000)
      : null;
    const localTimeStr = syncedIso ? formatAdminIsraelDateTime(syncedIso, false) : '';
    const ageStr = ageHours !== null ? formatAdminSyncAge(ageHours, isHe) : '';

    el.hidden = false;
    el.style.display = '';
    el.setAttribute('data-inventory-stale', isStale ? 'true' : 'false');
    el.setAttribute('data-inventory-synced-at', syncedIso);
    el.classList.toggle('is-stale', isStale);
    el.classList.toggle('is-fresh', !isStale);
    if (isStale) {
      el.setAttribute('role', 'alert');
    } else {
      el.setAttribute('role', 'status');
    }

    const headlineText = isHe
      ? 'נתוני הבונוס של אל על מתעדכנים פעם ביום'
      : 'EL AL bonus data updates once daily';
    const howItWorksText = isHe ? 'איך זה עובד?' : 'How it works?';
    const staleInlineCue = isHe ? 'נתוני המאגר ישנים' : 'Inventory outdated';
    const staleHint = isHe
      ? 'זמינות מושבי הבונוס עשויה להיות שונה באתר אל על.'
      : 'Live award seat availability may differ on EL AL.';
    const syncedMetaHtml = localTimeStr
      ? (isHe
          ? `עודכן לאחרונה: <span class="freshness-ts num" dir="ltr">${escapeHtml(localTimeStr)}</span>${ageStr ? ` <span class="freshness-age">(${escapeHtml(ageStr)})</span>` : ''}`
          : `Last updated: <span class="freshness-ts num" dir="ltr">${escapeHtml(localTimeStr)}</span>${ageStr ? ` <span class="freshness-age">(${escapeHtml(ageStr)})</span>` : ''}`)
      : (isStale
          ? (isHe ? 'טרם בוצע סנכרון פעיל למאגר' : 'No active inventory sync recorded')
          : (isHe ? 'מאגר מושבי הבונוס עודכן לאחרונה.' : 'Bonus seat inventory was recently updated.'));
    const twoPlusExplainHtml = isHe
      ? 'הסימון <span dir="ltr">«2+»</span> מציין שלפחות 2 מושבי בונוס הופיעו במחשבון אל על (הזמינות החיה במנוע ההזמנות, במיוחד בסאן דור, עלולה להיות נמוכה יותר). הזמינות והנקודות הסופיות נקבעות באתר אל על בעת ההזמנה.'
      : '“<span dir="ltr">2+</span>” means at least 2 bonus seats appeared in EL AL’s calculator (live booking availability, especially on Sun d’Or, may be lower). Final availability and points are confirmed on EL AL when booking.';
    const awardTagExplainHtml = isHe
      ? 'באתר אל על, כרטיס בונוס מסומן בתג <span class="award-help-tag-inline">בונוס זמין</span> (ובאנגלית <span class="award-help-tag-inline" dir="ltr">Award available</span>). התג מופיע רק אחרי התחברות לחשבון המתמיד, וכשיש בחשבון מספיק נקודות עבור כיוון אחד לנוסע (במחלקה שנבחרה). בלי התג, אותה טיסה דורשת יותר נקודות.'
      : 'On EL AL’s site, a bonus ticket carries the <span class="award-help-tag-inline" dir="ltr">Award available</span> tag. It appears only after you sign in to your Matmid account, and when the account holds enough points for one direction per traveller (in the chosen cabin). Without the tag, the same flight requires more points.';
    const nonAffilText = isHe
      ? 'אתר BonusFlights הוא כלי תכנון עצמאי ואינו שייך לאל על.'
      : 'BonusFlights is an independent planning tool and is not affiliated with EL AL.';

    el.innerHTML = `
      <details class="results-info-disclosure"${wasOpen ? ' open' : ''}>
        <summary class="results-info-summary">
          <span class="freshness-info-summary">
            <span class="results-info-icon" aria-hidden="true">${isStale ? '⚠️' : 'ℹ️'}</span>
            ${isStale ? `<span class="freshness-badge-stale">${escapeHtml(staleInlineCue)}</span><span class="results-info-sep" aria-hidden="true">·</span>` : ''}
            <span class="results-info-headline">${escapeHtml(headlineText)}</span>
            <span class="results-info-sep" aria-hidden="true">·</span>
            <strong class="results-info-cta">${escapeHtml(howItWorksText)}</strong>
          </span>
          <span class="freshness-chevron" aria-hidden="true">▾</span>
        </summary>
        <div class="freshness-info-body">
          <p class="results-info-sync-line">${syncedMetaHtml}${isStale ? ` — ${escapeHtml(staleHint)}` : ''}</p>
          <p class="results-info-twoplus">${twoPlusExplainHtml}</p>
          <p class="results-info-award-tag">${awardTagExplainHtml}</p>
          <p class="results-info-disclaimer">${escapeHtml(nonAffilText)}</p>
        </div>
      </details>
    `;
  }

  const ADMIN_MONTH_SHORT_HE = [
    '',
    'ינו׳',
    'פבר׳',
    'מרץ',
    'אפר׳',
    'מאי',
    'יונ׳',
    'יול׳',
    'אוג׳',
    'ספט׳',
    'אוק׳',
    'נוב׳',
    'דצמ׳'
  ];

  const ADMIN_MONTH_SHORT_EN = [
    '',
    'Jan',
    'Feb',
    'Mar',
    'Apr',
    'May',
    'Jun',
    'Jul',
    'Aug',
    'Sep',
    'Oct',
    'Nov',
    'Dec'
  ];

  function normalizeAdminSyncPeriods(sync) {
    const rawList = Array.isArray(sync && sync.periods)
      ? sync.periods
      : Array.isArray(sync && sync.months)
        ? sync.months
        : [];
    const holidayMonths = new Map();
    if (Array.isArray(state.upcomingHolidays)) {
      state.upcomingHolidays.forEach((h) => {
        const s = String(h.start_date || '').slice(0, 7);
        const e = String(h.end_date || '').slice(0, 7);
        const nmHe = String(h.name_he || h.holiday_name_he || '').trim();
        const nmEn = String(h.name_en || h.holiday_name_en || '').trim();
        [s, e].forEach((mKey) => {
          if (mKey.length === 7) {
            if (!holidayMonths.has(mKey)) {
              holidayMonths.set(mKey, { he: [], en: [] });
            }
            const bucket = holidayMonths.get(mKey);
            if (nmHe && !bucket.he.includes(nmHe)) bucket.he.push(nmHe);
            if (nmEn && !bucket.en.includes(nmEn)) bucket.en.push(nmEn);
          }
        });
      });
    }
    return rawList.map((item, idx) => {
      const pKey = String(item.period_key || item.month_key || item.start_date || '').slice(0, 7);
      const yr = Number(item.year || (pKey.length === 7 ? pKey.slice(0, 4) : 0));
      const mo = Number(item.month || (pKey.length === 7 ? pKey.slice(5, 7) : 0));
      const rows = Math.max(0, Number(item.rows_count ?? item.flights_count ?? 0));
      const dests = Math.max(0, Number(item.destinations_count ?? item.routes_count ?? 0));
      const rawSt = String(item.status || '').toUpperCase();
      const normSt =
        rawSt === 'COVERED' || rawSt === 'FRESH'
          ? 'COVERED'
          : rawSt === 'PARTIAL' || rawSt === 'DUE' || rawSt === 'STALE'
            ? (rows > 0 ? 'PARTIAL' : 'EMPTY')
            : rows > 0
              ? 'COVERED'
              : 'EMPTY';
      const fallbackBucket = holidayMonths.get(pKey) || { he: [], en: [] };
      const holidaysHe = Array.isArray(item.holidays_he)
        ? item.holidays_he.map((x) => String(x || '').trim()).filter(Boolean)
        : fallbackBucket.he.slice();
      const holidaysEn = Array.isArray(item.holidays_en)
        ? item.holidays_en.map((x) => String(x || '').trim()).filter(Boolean)
        : fallbackBucket.en.slice();
      const hasHoliday =
        item.has_school_holiday !== undefined
          ? Boolean(item.has_school_holiday)
          : (holidaysHe.length > 0 || holidaysEn.length > 0 || holidayMonths.has(pKey));
      return {
        index: Number(item.period_index || idx + 1),
        periodKey: pKey || `P${idx + 1}`,
        year: yr,
        month: mo,
        status: normSt,
        rowsCount: rows,
        destinationsCount: dests,
        lastSyncedAtUtc: item.last_synced_at_utc || item.last_synced_at || null,
        hasHoliday,
        holidaysHe,
        holidaysEn
      };
    });
  }

  async function refreshAdminBonusSync() {
    if (!state.auth || !state.auth.authenticated || !state.auth.isAdmin) return;
    state.isAdminSyncRefreshing = true;
    renderAdminBonusSync();
    try {
      const res = await apiGet('/api/v1/admin/bonus-sync-status');
      if (res && res.admin_bonus_sync) {
        state.adminBonusSync = res.admin_bonus_sync;
      }
    } catch (err) {
      if (err && (err.status === 401 || err.status === 403)) {
        state.auth.isAdmin = false;
        state.adminBonusSync = null;
      }
    } finally {
      state.isAdminSyncRefreshing = false;
      renderAdminBonusSync();
    }
  }

  async function toggleTuesdayDealFeatureAdmin() {
    if (!state.auth || !state.auth.authenticated || !state.auth.isAdmin) return;
    if (state.tuesdayDealFeatureToggleBusy) return;
    const currEnabled =
      state.tuesdayDealStatus && typeof state.tuesdayDealStatus.feature_enabled === 'boolean'
        ? state.tuesdayDealStatus.feature_enabled
        : true;
    const nextEnabled = !currEnabled;
    state.tuesdayDealFeatureToggleBusy = true;
    renderAdminBonusSync();
    try {
      const overrideParam = getTuesdayNowOverrideParam();
      const qs = overrideParam ? `?as_of=${encodeURIComponent(overrideParam)}` : '';
      const res = await apiSend('POST', `/api/v1/admin/tuesday-deal-feature${qs}`, {
        enabled: nextEnabled
      });
      if (res && typeof res.feature_enabled === 'boolean') {
        if (state.tuesdayDealStatus && typeof state.tuesdayDealStatus === 'object') {
          state.tuesdayDealStatus.feature_enabled = res.feature_enabled;
          state.tuesdayDealStatus.should_show_banner = Boolean(res.should_show_banner);
        }
      }
      await loadTuesdayDealStatus();
    } catch (_err) {
      // Keep previous state on error
    } finally {
      state.tuesdayDealFeatureToggleBusy = false;
      renderAdminBonusSync();
      renderTuesdayDealStrip();
    }
  }

  function renderAdminBonusSync() {
    const slot = document.getElementById('admin-bonus-sync-slot');
    const atcMount = document.getElementById('atc-admin-bonus-sync-mount');
    const mini = document.getElementById('auth-admin-sync-mini');
    const desktopMenuAdminBtn = document.getElementById('btn-menu-admin');
    const mobileMoreAdminBtn = document.getElementById('btn-mobile-more-admin');
    const desktopMenuAdminLabel = document.getElementById('label-menu-admin');
    const mobileMoreAdminLabel = document.getElementById('label-mobile-more-admin');
    const desktopMenuAdminPill = document.getElementById('menu-admin-health-pill');
    const mobileMoreAdminPill = document.getElementById('mobile-more-admin-health-pill');
    const isHe = state.locale === 'he';
    const isAdminSession = Boolean(
      state.auth && state.auth.authenticated && state.auth.isAdmin
    );
    const isAdminWithSync = Boolean(isAdminSession && state.adminBonusSync);

    // Main consumer search screen stays 100% free of admin chrome at all times
    if (slot) {
      slot.innerHTML = '';
      slot.setAttribute('hidden', '');
      slot.style.display = 'none';
    }

    const hideAdminMenuControls = () => {
      [desktopMenuAdminBtn, mobileMoreAdminBtn].forEach((btn) => {
        if (!btn) return;
        btn.setAttribute('hidden', '');
        btn.style.display = 'none';
      });
      [desktopMenuAdminLabel, mobileMoreAdminLabel].forEach((lbl) => {
        if (!lbl) return;
        lbl.textContent = '';
      });
      [desktopMenuAdminPill, mobileMoreAdminPill].forEach((pill) => {
        if (!pill) return;
        pill.textContent = '';
        pill.removeAttribute('data-tone');
        pill.setAttribute('hidden', '');
      });
    };

    if (!isAdminSession) {
      hideAdminMenuControls();
      if (mini) {
        mini.innerHTML = '';
        mini.setAttribute('hidden', '');
        mini.style.display = 'none';
      }
      if (atcMount) {
        atcMount.innerHTML = '';
      }
      return;
    }

    const adminMenuTxt = isHe ? 'ניהול ואדמין' : 'Admin Console';
    if (desktopMenuAdminLabel) desktopMenuAdminLabel.textContent = adminMenuTxt;
    if (mobileMoreAdminLabel) mobileMoreAdminLabel.textContent = adminMenuTxt;
    [desktopMenuAdminBtn, mobileMoreAdminBtn].forEach((btn) => {
      if (!btn) return;
      btn.removeAttribute('hidden');
      btn.style.display = 'flex';
    });

    if (!isAdminWithSync) {
      [desktopMenuAdminPill, mobileMoreAdminPill].forEach((pill) => {
        if (!pill) return;
        pill.textContent = '';
        pill.removeAttribute('data-tone');
        pill.setAttribute('hidden', '');
      });
      if (mini) {
        mini.innerHTML = '';
        mini.setAttribute('hidden', '');
        mini.style.display = 'none';
      }
      if (atcMount) {
        atcMount.innerHTML = '';
      }
      return;
    }

    const sync = state.adminBonusSync;
    const periods = normalizeAdminSyncPeriods(sync);
    const periodTotal = Number(sync.period_count || sync.total_periods_count || periods.length || 12);
    const coveredCount =
      sync.covered_periods_count !== undefined
        ? Number(sync.covered_periods_count)
        : periods.filter((p) => p.status === 'COVERED').length;
    const nonEmptyCount = periods.filter((p) => p.rowsCount > 0).length;

    const healthState = String(sync.health_state || (nonEmptyCount > 0 ? 'HEALTHY' : 'EMPTY')).toUpperCase();
    const healthLabel =
      healthState === 'HEALTHY'
        ? (isHe ? 'סנכרון תקין' : 'Sync Healthy')
        : healthState === 'PARTIAL'
          ? (isHe ? 'כיסוי חלקי' : 'Partial Coverage')
          : healthState === 'DELAYED'
            ? (isHe ? 'נדרש רענון' : 'Refresh Recommended')
            : healthState === 'STALE'
              ? (isHe ? 'נתונים מיושנים' : 'Sync Stale')
              : (isHe ? 'מאגר ריק' : 'Empty DB');

    const chart = sync.award_chart_status && typeof sync.award_chart_status === 'object'
      ? sync.award_chart_status
      : null;
    const chartLevel = chart
      ? String(chart.alert_level || (chart.is_expired ? 'EXPIRED' : chart.is_expiring_soon ? 'WARNING' : 'OK')).toUpperCase()
      : 'OK';

    let menuPillText = isHe ? 'תקין' : 'OK';
    let menuPillTone = 'healthy';
    if (chartLevel === 'EXPIRED') {
      menuPillText = isHe ? 'מחירון פג' : 'Chart expired';
      menuPillTone = 'danger';
    } else if (healthState === 'STALE' || healthState === 'EMPTY') {
      menuPillText = healthState === 'EMPTY' ? (isHe ? 'מאגר ריק' : 'Empty') : (isHe ? 'מיושן' : 'Stale');
      menuPillTone = 'danger';
    } else if (chartLevel === 'WARNING') {
      menuPillText = isHe ? 'מחירון פוקע' : 'Chart soon';
      menuPillTone = 'warn';
    } else if (healthState === 'PARTIAL' || healthState === 'DELAYED') {
      menuPillText = healthState === 'PARTIAL' ? (isHe ? 'חלקי' : 'Partial') : (isHe ? 'רענון' : 'Refresh');
      menuPillTone = 'warn';
    }
    [desktopMenuAdminPill, mobileMoreAdminPill].forEach((pill) => {
      if (!pill) return;
      pill.textContent = menuPillText;
      pill.setAttribute('data-tone', menuPillTone);
      pill.removeAttribute('hidden');
    });

    const lastSyncIso = sync.last_synced_at_utc || sync.last_synced_at || null;
    const lastDtFull = lastSyncIso
      ? formatAdminIsraelDateTime(lastSyncIso, false)
      : (isHe ? 'טרם סונכרן' : 'Never synced');
    const lastDtShort = lastSyncIso
      ? formatAdminIsraelDateTime(lastSyncIso, true)
      : (isHe ? 'טרם סונכרן' : 'Never synced');
    const lastAgeVal = sync.last_sync_age_hours !== undefined ? sync.last_sync_age_hours : sync.age_hours;
    const lastAgeTxt = formatAdminSyncAge(lastAgeVal, isHe);
    const totalRowsFmt = Number(sync.total_active_rows ?? sync.total_rows ?? 0).toLocaleString('en-US');
    const destCnt = Number(sync.active_destinations_count ?? sync.destinations_count ?? 0);
    const horizonDays = Number(sync.horizon_days || 350);

    if (mini) {
      mini.setAttribute('data-health', healthState);
      mini.setAttribute('role', 'button');
      mini.setAttribute('tabindex', '0');
      mini.innerHTML = `
        <div class="auth-admin-mini-top">
          <span class="auth-admin-mini-title">🛡️ ${isHe ? 'סנכרון בונוס (אדמין)' : 'Award Sync (Admin)'}</span>
          <span class="auth-admin-mini-badge">${escapeHtml(healthLabel)}</span>
        </div>
        <div class="auth-admin-mini-meta">
          <span class="num" dir="ltr">${coveredCount}/${periodTotal}</span> ${isHe ? 'חודשים' : 'months'} ·
          <span class="num" dir="ltr">${escapeHtml(totalRowsFmt)}</span> ${isHe ? 'טיסות' : 'flights'} ·
          ${lastSyncIso ? `<span class="num" dir="ltr">${escapeHtml(lastDtShort)}</span>` : escapeHtml(lastDtShort)} (${escapeHtml(lastAgeTxt)})
        </div>
        <span class="auth-admin-mini-link" id="btn-open-admin-analytics">${isHe ? 'פתיחת מרכז ניהול ואנליטיקס ‹' : 'Open Admin Console ›'}</span>
      `;
      mini.removeAttribute('hidden');
      mini.style.display = 'flex';
    }

    if (!atcMount) return;

    const maxPeriodRows = Math.max(1, ...periods.map((p) => p.rowsCount));
    const sparkHtml = periods
      .map(
        (p) =>
          `<span class="admin-horizon-pip" data-status="${escapeHtml(p.status)}"></span>`
      )
      .join('');

    const periodsHtml = periods
      .map((p) => {
        const mLabel =
          p.month >= 1 && p.month <= 12
            ? (isHe ? ADMIN_MONTH_SHORT_HE[p.month] : ADMIN_MONTH_SHORT_EN[p.month])
            : escapeHtml(p.periodKey);
        const yrShort = p.year >= 2000 ? String(p.year).slice(-2) : '';
        const fillPct =
          p.status === 'EMPTY' || p.rowsCount <= 0
            ? 0
            : Math.max(18, Math.min(100, Math.round((p.rowsCount / maxPeriodRows) * 100)));
        const rowsLabel = p.rowsCount > 0 ? p.rowsCount.toLocaleString('en-US') : '—';
        const destLabel =
          p.rowsCount > 0
            ? `<span class="num" dir="ltr">${p.destinationsCount}</span> ${isHe ? 'יעדים' : 'dest'}`
            : (isHe ? 'ללא מלאי' : 'Empty');
        const stTitle =
          p.status === 'COVERED'
            ? (isHe ? 'מכוסה' : 'Covered')
            : p.status === 'PARTIAL'
              ? (isHe ? 'כיסוי חלקי' : 'Partial')
              : (isHe ? 'ללא נתונים' : 'Empty');
        const syncShort = p.lastSyncedAtUtc ? ` · ${formatAdminIsraelDateTime(p.lastSyncedAtUtc, true)}` : '';
        const holidayNames = isHe ? p.holidaysHe : p.holidaysEn;
        const holidaySuffix = p.hasHoliday && holidayNames.length > 0 ? ` · ${holidayNames.join(', ')}` : '';
        const cellTitle = `${p.periodKey} — ${stTitle}${syncShort}${holidaySuffix}`;
        const isWpAdmin = isWorkplaceModeProfile(state.profile);
        const holidayTip = isWpAdmin
          ? (holidayNames.length > 0
              ? (isHe ? `חופשות במשק: ${holidayNames.join(' · ')}` : `Workplace holidays: ${holidayNames.join(' · ')}`)
              : (isHe ? 'חופשות במשק בחודש זה' : 'Workplace holidays in this month'))
          : (holidayNames.length > 0
              ? (isHe ? `חופשות מוסדות חינוך: ${holidayNames.join(' · ')}` : `School holidays: ${holidayNames.join(' · ')}`)
              : (isHe ? 'חופשת מוסדות חינוך בחודש זה' : 'School holiday in this month'));
        const holidayMark = p.hasHoliday
          ? `<span class="admin-period-holiday" title="${escapeHtml(holidayTip)}" aria-hidden="true">✦</span>`
          : '';
        return `
          <div class="admin-period-cell" data-admin-period="${escapeHtml(p.periodKey)}" data-status="${escapeHtml(p.status)}" title="${escapeHtml(cellTitle)}">
            <div class="admin-period-head">
              <span class="admin-period-month">${mLabel} <span class="admin-period-yr" dir="ltr">${escapeHtml(yrShort)}</span></span>
              ${holidayMark}
            </div>
            <div class="admin-period-meter" aria-hidden="true">
              <div class="admin-period-meter-fill" style="width: ${fillPct}%;"></div>
            </div>
            <div class="admin-period-foot">
              <span class="admin-period-rows" dir="ltr">${escapeHtml(rowsLabel)}</span>
              <span class="admin-period-dests">${destLabel}</span>
            </div>
          </div>`;
      })
      .join('');

    const sourceTag = isHe
      ? `🧩 תוסף כרום ידני · <span class="num" dir="ltr">${horizonDays}</span> ימים`
      : `🧩 Manual Chrome Extension · <span class="num" dir="ltr">${horizonDays}d</span>`;

    const guidanceNote =
      nonEmptyCount === periodTotal && healthState === 'HEALTHY'
        ? (isHe
            ? 'כיסוי שנתי מלא מסנכרון ידני בדפדפן מחובר לאל על (ללא משיכה מרחוק).'
            : 'Full-year coverage from manual browser-assisted EL AL extension sync.')
        : nonEmptyCount > 0
          ? (isHe
              ? `מכוסים ${coveredCount} מתוך ${periodTotal} חודשים — לרענון מלא הפעל סנכרון ידני מתוסף הכרום.`
              : `${coveredCount} of ${periodTotal} months covered — run manual Chrome extension sync to refresh.`)
          : (isHe
              ? 'לא נמצאו טיסות בונוס במסד הנתונים — הפעל סנכרון ידני מתוסף הכרום.'
              : 'No award flights in database — run manual sync from the Chrome extension.');

    const formatChartDateDdMmYyyy = (isoStr) => {
      const m = String(isoStr || '').trim().match(/^(\d{4})-(\d{2})-(\d{2})/);
      return m ? `${m[3]}.${m[2]}.${m[1]}` : String(isoStr || '');
    };
    let chartSummaryBadgeHtml = '';
    let chartBannerHtml = '';
    if (chart) {
      const chartEndFmt = formatChartDateDdMmYyyy(chart.sale_end_day);
      const chartDestCnt = Number(chart.destinations_count || 0);
      const chartDaysLeft = Math.max(0, Number(chart.days_until_expiry ?? 0));
      const chartSyncUrl = String(
        chart.sync_page_url || 'https://www.elal.com/heb/frequentflyer/awardtickets'
      );
      if (chartLevel === 'EXPIRED') {
        chartSummaryBadgeHtml = `<span class="admin-award-chart-summary-badge is-expired">${isHe ? '🚨 מחירון פג תוקף' : '🚨 Chart expired'}</span>`;
      } else if (chartLevel === 'WARNING') {
        const warnBadgeTxt =
          chartDaysLeft === 0
            ? (isHe ? '⚠️ מחירון פוקע היום' : '⚠️ Chart expires today')
            : (isHe ? `⚠️ מחירון פוקע בעוד ${chartDaysLeft} ימים` : `⚠️ Chart expires in ${chartDaysLeft}d`);
        chartSummaryBadgeHtml = `<span class="admin-award-chart-summary-badge is-warning">${warnBadgeTxt}</span>`;
      }
      const chartMsgHtml =
        chartLevel === 'EXPIRED'
          ? (isHe
              ? `🚨 מחירון הנקודות של אל על פג תוקף (<span class="admin-sync-mono" dir="ltr">${escapeHtml(chartEndFmt)}</span>) — יש לסנכרן את מחירון הרבעון החדש`
              : `🚨 EL AL award chart expired (<span class="admin-sync-mono" dir="ltr">${escapeHtml(chartEndFmt)}</span>) — sync the new quarterly chart`)
          : chartLevel === 'WARNING'
            ? (chartDaysLeft === 0
                ? (isHe
                    ? `⚠️ מחירון הנקודות של אל על פוקע היום (<span class="admin-sync-mono" dir="ltr">${escapeHtml(chartEndFmt)}</span>) — מומלץ לסנכרן רבעון חדש`
                    : `⚠️ EL AL award chart expires today (<span class="admin-sync-mono" dir="ltr">${escapeHtml(chartEndFmt)}</span>) — quarterly sync recommended`)
                : (isHe
                    ? `⚠️ מחירון הנקודות של אל על פוקע בעוד <span class="admin-sync-mono" dir="ltr">${chartDaysLeft}</span> ימים (<span class="admin-sync-mono" dir="ltr">${escapeHtml(chartEndFmt)}</span>) — מומלץ לסנכרן רבעון חדש`
                    : `⚠️ EL AL award chart expires in <span class="admin-sync-mono" dir="ltr">${chartDaysLeft}</span> days (<span class="admin-sync-mono" dir="ltr">${escapeHtml(chartEndFmt)}</span>) — quarterly sync recommended`))
            : (isHe
                ? `✓ מחירון נקודות אל על בתוקף עד <span class="admin-sync-mono" dir="ltr">${escapeHtml(chartEndFmt)}</span> · <span class="admin-sync-mono" dir="ltr">${chartDestCnt}</span> יעדים`
                : `✓ EL AL award chart valid until <span class="admin-sync-mono" dir="ltr">${escapeHtml(chartEndFmt)}</span> · <span class="admin-sync-mono" dir="ltr">${chartDestCnt}</span> destinations`);
      const reminderNoteHtml =
        chartLevel === 'EXPIRED' && chart.expiry_reminder_sent_at
          ? `<span class="admin-award-chart-reminder">${isHe ? 'תזכורת מייל נשלחה:' : 'Reminder emailed:'} <span class="admin-sync-mono" dir="ltr">${escapeHtml(formatAdminIsraelDateTime(chart.expiry_reminder_sent_at, true))}</span></span>`
          : '';
      const chartCtaLabel =
        chartLevel === 'OK'
          ? (isHe ? 'פתח מחירון באל על ↗' : 'Open EL AL chart ↗')
          : (isHe ? 'פתח לסנכרון רבעוני באל על ↗' : 'Open EL AL to sync chart ↗');
      chartBannerHtml = `
        <div class="admin-award-chart-status" id="admin-award-chart-status" data-award-chart-level="${escapeHtml(chartLevel)}">
          <div class="admin-award-chart-text">
            <span class="admin-award-chart-msg">${chartMsgHtml}</span>
            ${reminderNoteHtml}
          </div>
          <a class="admin-award-chart-link" href="${escapeHtml(chartSyncUrl)}" target="_blank" rel="noopener noreferrer">${escapeHtml(chartCtaLabel)}</a>
        </div>
      `;
    }

    atcMount.innerHTML = `
      <details class="admin-sync-telemetry" id="admin-bonus-sync-panel" data-health="${escapeHtml(healthState)}"${state.isAdminSyncExpanded ? ' open' : ''}>
        <summary class="admin-sync-summary">
          <div class="admin-sync-summary-main">
            <span class="admin-sync-crest">🛡️ ${isHe ? 'אדמין · סנכרון מלאי' : 'Admin · Inventory Sync'}</span>
            <span class="admin-sync-health-pill">● ${escapeHtml(healthLabel)}</span>
            ${chartSummaryBadgeHtml}
            <span class="admin-sync-stat">
              <strong>${isHe ? 'סנכרון אחרון:' : 'Last sync:'}</strong>
              ${lastSyncIso ? `<span class="admin-sync-mono" dir="ltr">${escapeHtml(lastDtFull)}</span>` : escapeHtml(lastDtFull)}
              <span class="admin-sync-age">(${escapeHtml(lastAgeTxt)})</span>
            </span>
            <span class="admin-sync-sep" aria-hidden="true">│</span>
            <span class="admin-sync-stat">
              <span class="admin-sync-mono" dir="ltr">${escapeHtml(totalRowsFmt)}</span> ${isHe ? 'טיסות' : 'flights'} ·
              <span class="admin-sync-mono" dir="ltr">${destCnt}</span> ${isHe ? 'יעדים' : 'routes'} ·
              <span class="admin-sync-mono" dir="ltr">${coveredCount}/${periodTotal}</span> ${isHe ? 'חודשים' : 'months'}
            </span>
          </div>
          <div class="admin-sync-summary-end">
            <span class="admin-horizon-spark" aria-hidden="true">${sparkHtml}</span>
            <span class="admin-sync-chevron" aria-hidden="true">▾</span>
          </div>
        </summary>
        <div class="admin-sync-drawer">
          ${chartBannerHtml}
          <div class="admin-sync-toolbar">
            <div class="admin-sync-toolbar-info">
              <span class="admin-sync-source-tag">${sourceTag}</span>
              <span class="admin-sync-mode-note">${escapeHtml(guidanceNote)}</span>
            </div>
            <button type="button" class="btn-admin-sync-refresh" id="btn-refresh-admin-sync"${state.isAdminSyncRefreshing ? ' disabled' : ''}>${state.isAdminSyncRefreshing ? (isHe ? '⏳ מרענן...' : '⏳ Refreshing...') : (isHe ? '↻ בדיקת סטטוס חיה' : '↻ Refresh Status')}</button>
          </div>
          <div class="admin-periods-grid" id="admin-periods-grid">${periodsHtml}</div>
        </div>
      </details>
    `;

    const detailsEl = document.getElementById('admin-bonus-sync-panel');
    if (detailsEl) {
      detailsEl.addEventListener('toggle', () => {
        state.isAdminSyncExpanded = Boolean(detailsEl.open);
      });
    }
    const refreshBtn = document.getElementById('btn-refresh-admin-sync');
    if (refreshBtn) {
      refreshBtn.addEventListener('click', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        refreshAdminBonusSync();
      });
    }
  }

  function syncMarketingStateFromUser(user) {
    if (!user || typeof user !== 'object') {
      state.marketingOptIn = false;
      state.marketingStatus = 'UNSET';
      state.marketingBannerDismissed = false;
      state.marketingTopics = {
        tuesday_deals: true,
        hot_drops: true,
        holidays_weekends: true
      };
      return;
    }
    const prefs =
      user.notification_preferences && typeof user.notification_preferences === 'object'
        ? user.notification_preferences
        : {};
    const optIn = Boolean(prefs.marketing_opt_in);
    const rawStatus = String(prefs.marketing_status || '').trim().toUpperCase();
    let status = 'UNSET';
    if (rawStatus === 'OPTED_IN' || rawStatus === 'OPTED_OUT' || rawStatus === 'UNSET') {
      status = optIn ? 'OPTED_IN' : rawStatus;
    } else {
      status = optIn ? 'OPTED_IN' : 'UNSET';
    }
    const rawTopics =
      prefs.marketing_topics && typeof prefs.marketing_topics === 'object'
        ? prefs.marketing_topics
        : {};
    state.marketingOptIn = optIn;
    state.marketingStatus = status;
    state.marketingBannerDismissed = Boolean(prefs.marketing_banner_dismissed);
    state.marketingTopics = {
      tuesday_deals: rawTopics.tuesday_deals !== false,
      hot_drops: rawTopics.hot_drops !== false,
      holidays_weekends: rawTopics.holidays_weekends !== false
    };
  }

  function renderMarketingControls() {
    const isAuthed = Boolean(state.auth && state.auth.authenticated && state.auth.user);
    const isVerified = Boolean(
      isAuthed &&
        state.auth.user &&
        state.auth.user.email_verified !== false &&
        String(state.auth.user.email || '').trim()
    );
    const busy = Boolean(state.marketingBusy);
    const topics = state.marketingTopics || {
      tuesday_deals: true,
      hot_drops: true,
      holidays_weekends: true
    };

    const masterEl = document.getElementById('input-marketing-opt-in');
    if (masterEl) {
      masterEl.checked = Boolean(state.marketingOptIn);
      masterEl.disabled = busy;
    }

    const topicMap = [
      ['input-marketing-topic-tuesday', topics.tuesday_deals !== false],
      ['input-marketing-topic-hot', topics.hot_drops !== false],
      ['input-marketing-topic-holidays', topics.holidays_weekends !== false]
    ];
    topicMap.forEach(([id, checkedVal]) => {
      const el = document.getElementById(id);
      if (el) {
        el.checked = Boolean(checkedVal);
        el.disabled = busy;
      }
    });

    const topicsListEl = document.getElementById('auth-marketing-topics-list');
    if (topicsListEl) {
      topicsListEl.classList.toggle('is-muted', !state.marketingOptIn);
    }

    const bannerEl = document.getElementById('marketing-optin-banner');
    if (bannerEl) {
      const shouldShowBanner = Boolean(
        isAuthed &&
          isVerified &&
          state.marketingStatus === 'UNSET' &&
          !state.marketingOptIn &&
          !state.marketingBannerDismissed
      );
      if (shouldShowBanner) {
        bannerEl.removeAttribute('hidden');
      } else {
        bannerEl.setAttribute('hidden', '');
      }
      ['btn-marketing-banner-accept', 'btn-marketing-banner-decline', 'btn-marketing-banner-close'].forEach(
        (btnId) => {
          const btn = document.getElementById(btnId);
          if (btn) btn.disabled = busy;
        }
      );
    }
  }

  async function saveMarketingPreferences(patch, opts) {
    if (!state.auth || !state.auth.authenticated || state.marketingBusy) return false;
    const options = opts || {};
    const prevOptIn = Boolean(state.marketingOptIn);
    const prevStatus = state.marketingStatus;
    const prevDismissed = Boolean(state.marketingBannerDismissed);
    const prevTopics = { ...(state.marketingTopics || {}) };

    const prefPayload = {
      preferred_locale: state.locale === 'en' ? 'en' : 'he'
    };
    if (Object.prototype.hasOwnProperty.call(patch, 'marketing_opt_in')) {
      const nextOptIn = Boolean(patch.marketing_opt_in);
      prefPayload.marketing_opt_in = nextOptIn;
      state.marketingOptIn = nextOptIn;
      state.marketingStatus = nextOptIn ? 'OPTED_IN' : 'OPTED_OUT';
      state.marketingBannerDismissed = true;
    }
    if (Object.prototype.hasOwnProperty.call(patch, 'marketing_banner_dismissed')) {
      prefPayload.marketing_banner_dismissed = Boolean(patch.marketing_banner_dismissed);
      state.marketingBannerDismissed = Boolean(patch.marketing_banner_dismissed);
    }
    if (patch.marketing_topics && typeof patch.marketing_topics === 'object') {
      const nextTopics = {
        tuesday_deals:
          patch.marketing_topics.tuesday_deals !== undefined
            ? Boolean(patch.marketing_topics.tuesday_deals)
            : prevTopics.tuesday_deals !== false,
        hot_drops:
          patch.marketing_topics.hot_drops !== undefined
            ? Boolean(patch.marketing_topics.hot_drops)
            : prevTopics.hot_drops !== false,
        holidays_weekends:
          patch.marketing_topics.holidays_weekends !== undefined
            ? Boolean(patch.marketing_topics.holidays_weekends)
            : prevTopics.holidays_weekends !== false
      };
      prefPayload.marketing_topics = nextTopics;
      state.marketingTopics = nextTopics;
    }

    state.marketingBusy = true;
    renderMarketingControls();
    try {
      const res = await apiSend('PUT', '/api/v1/auth/notifications', {
        notifications_enabled: Boolean(state.notificationsOptIn),
        notification_preferences: prefPayload
      });
      if (res && res.user) {
        state.auth.user = res.user;
        syncMarketingStateFromUser(res.user);
      }
      if (options.feedbackHe || options.feedbackEn) {
        state.saveFeedbackHe = options.feedbackHe || null;
        state.saveFeedbackEn = options.feedbackEn || null;
      }
      state.marketingBusy = false;
      renderAuthControls();
      return true;
    } catch (err) {
      state.marketingOptIn = prevOptIn;
      state.marketingStatus = prevStatus;
      state.marketingBannerDismissed = prevDismissed;
      state.marketingTopics = prevTopics;
      state.marketingBusy = false;
      if (err && err.status === 401) {
        await handleSignOut();
      } else {
        renderAuthControls();
      }
      return false;
    }
  }

  function renderAuthControls() {
    const isHe = state.locale === 'he';
    const isAuthed = Boolean(state.auth && state.auth.authenticated && state.auth.user);
    const userEmail = isAuthed && state.auth.user ? String(state.auth.user.email || '') : '';

    const btnHeaderAuth = document.getElementById('btn-header-auth');
    const btnHeaderAccount = document.getElementById('btn-header-account');
    const btnHeaderSignout = document.getElementById('btn-header-signout');
    if (btnHeaderAuth) {
      if (isAuthed) {
        btnHeaderAuth.setAttribute('hidden', '');
        btnHeaderAuth.style.display = 'none';
        btnHeaderAuth.setAttribute('aria-expanded', 'false');
      } else {
        btnHeaderAuth.removeAttribute('hidden');
        btnHeaderAuth.style.display = 'inline-flex';
        btnHeaderAuth.setAttribute('aria-expanded', state.isAuthPopoverOpen ? 'true' : 'false');
        const authLbl = document.getElementById('header-auth-label');
        if (authLbl) authLbl.textContent = isHe ? 'כניסה' : 'Sign in';
      }
    }
    if (btnHeaderAccount) {
      if (isAuthed) {
        btnHeaderAccount.removeAttribute('hidden');
        btnHeaderAccount.style.display = 'inline-flex';
        btnHeaderAccount.setAttribute('aria-expanded', state.isAuthPopoverOpen ? 'true' : 'false');
        const accEmailEl = document.getElementById('header-account-email');
        if (accEmailEl) accEmailEl.textContent = userEmail;
        const accShortEl = document.getElementById('header-account-short');
        if (accShortEl) accShortEl.textContent = isHe ? 'חשבון' : 'Account';
      } else {
        btnHeaderAccount.setAttribute('hidden', '');
        btnHeaderAccount.style.display = 'none';
        btnHeaderAccount.setAttribute('aria-expanded', 'false');
      }
    }
    if (btnHeaderSignout) {
      if (isAuthed) {
        btnHeaderSignout.removeAttribute('hidden');
        btnHeaderSignout.style.display = 'inline-flex';
        btnHeaderSignout.textContent = isHe ? 'התנתקות' : 'Sign out';
      } else {
        btnHeaderSignout.setAttribute('hidden', '');
        btnHeaderSignout.style.display = 'none';
      }
    }

    const authCard = document.getElementById('profile-auth-card');
    if (authCard) {
      authCard.classList.toggle('profile-auth-card-signed-in', isAuthed);
    }

    const guestPanel = document.getElementById('auth-guest-panel');
    const userPanel = document.getElementById('auth-user-panel');
    if (guestPanel) {
      if (isAuthed) {
        guestPanel.setAttribute('hidden', '');
        guestPanel.style.display = 'none';
      } else {
        guestPanel.removeAttribute('hidden');
        guestPanel.style.display = 'flex';
      }
    }
    if (userPanel) {
      if (isAuthed) {
        userPanel.removeAttribute('hidden');
        userPanel.style.display = 'flex';
      } else {
        userPanel.setAttribute('hidden', '');
        userPanel.style.display = 'none';
      }
    }

    const emailEl = document.getElementById('auth-user-email');
    if (emailEl) {
      emailEl.textContent = userEmail;
    }

    const notifCheckbox = document.getElementById('input-notifications-opt-in');
    if (notifCheckbox) {
      notifCheckbox.checked = Boolean(state.notificationsOptIn);
    }
    renderMarketingControls();

    const confirmBar = document.getElementById('auth-delete-confirm-bar');
    if (confirmBar) {
      if (isAuthed && state.confirmingDeleteProfile) {
        confirmBar.removeAttribute('hidden');
        confirmBar.style.display = 'flex';
      } else {
        confirmBar.setAttribute('hidden', '');
        confirmBar.style.display = 'none';
      }
    }

    const statusNote = document.getElementById('auth-status-note');
    if (statusNote) {
      const msg = isHe ? state.authNoticeHe : state.authNoticeEn;
      if (!isAuthed && msg) {
        statusNote.textContent = msg;
        statusNote.removeAttribute('hidden');
        statusNote.style.display = 'block';
      } else {
        statusNote.textContent = '';
        statusNote.setAttribute('hidden', '');
        statusNote.style.display = 'none';
      }
    }

    const fbMsg = isHe ? state.saveFeedbackHe : state.saveFeedbackEn;
    ['auth-save-feedback', 'profile-save-feedback'].forEach((fbId) => {
      const feedbackEl = document.getElementById(fbId);
      if (!feedbackEl) return;
      if (isAuthed && fbMsg) {
        feedbackEl.textContent = fbMsg;
        feedbackEl.removeAttribute('hidden');
        feedbackEl.style.display = 'block';
      } else {
        feedbackEl.textContent = '';
        feedbackEl.setAttribute('hidden', '');
        feedbackEl.style.display = 'none';
      }
    });

    renderProfileSaveError();
    renderAdminBonusSync();
    syncApplyProfileButtonLabel();
    if (state.isTuesdayDealOpen) {
      renderTuesdayDealModalContent();
    }
  }

  function syncApplyProfileButtonLabel() {
    const btnApplyProfile = document.getElementById('btn-apply-profile-sheet');
    if (!btnApplyProfile) return;
    const isHe = state.locale === 'he';
    const isWp = isWorkplaceModeProfile(state.profile);
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    let heLbl;
    let enLbl;
    if (isAuthed) {
      heLbl = isWp ? '✓ שמור ועדכן הרכב נוסעים' : '✓ שמור ועדכן הרכב משפחה';
      enLbl = isWp ? '✓ Save & Apply Travelers' : '✓ Save & Apply Family';
    } else {
      heLbl = isWp ? '✓ עדכן הרכב נוסעים והצג חופשות' : '✓ עדכן הרכב משפחה והצג חופשות';
      enLbl = isWp ? '✓ Apply Travelers & Show Vacations' : '✓ Apply Family & Show Vacations';
    }
    btnApplyProfile.setAttribute('data-he', heLbl);
    btnApplyProfile.setAttribute('data-en', enLbl);
    btnApplyProfile.textContent = isHe ? heLbl : enLbl;
  }

  function renderProfileControls() {
    if (!state.profile) {
      state.profile = createCleanGuestProfile();
    }
    renderAuthControls();
    const isHe = state.locale === 'he';
    syncHouseholdMatmidBalance(false);
    const adultsCount = Math.max(1, Math.min(6, Number(state.profile.adults_count || 2)));
    const kidsCount = Array.isArray(state.profile.children) ? state.profile.children.length : 0;
    const adultsInput = document.getElementById('prof-adults-count');
    if (adultsInput) adultsInput.value = adultsCount;
    const adultsDisplay = document.getElementById('prof-adults-display');
    if (adultsDisplay) adultsDisplay.textContent = String(adultsCount);
    const childrenDisplay = document.getElementById('prof-children-display');
    if (childrenDisplay) childrenDisplay.textContent = String(kidsCount);
    const btnAdultsMinus = document.querySelector('.btn-stepper-adults-minus');
    const btnAdultsPlus = document.querySelector('.btn-stepper-adults-plus');
    const btnKidsMinus = document.querySelector('.btn-stepper-children-minus');
    const btnKidsPlus = document.querySelector('.btn-stepper-children-plus');
    if (btnAdultsMinus) btnAdultsMinus.disabled = adultsCount <= 1;
    if (btnAdultsPlus) btnAdultsPlus.disabled = adultsCount >= 6;
    if (btnKidsMinus) btnKidsMinus.disabled = kidsCount <= 0;
    if (btnKidsPlus) btnKidsPlus.disabled = kidsCount >= 6;

    const isAuthedProfile = Boolean(state.auth && state.auth.authenticated);
    const guestLockEl = document.getElementById('profile-matmid-guest-lock');
    const matmidControlsEl = document.getElementById('profile-matmid-controls');
    const matmidPointsInput = document.getElementById('prof-matmid-points');
    const clearMatmidBtn = document.getElementById('btn-clear-matmid-points');
    const flycardToggleWrap = document.getElementById('profile-flycard-toggle');
    if (guestLockEl && matmidControlsEl) {
      if (isAuthedProfile) {
        guestLockEl.setAttribute('hidden', '');
        guestLockEl.style.display = 'none';
        matmidControlsEl.removeAttribute('hidden');
        matmidControlsEl.style.display = 'flex';
        matmidControlsEl.setAttribute('data-guest-locked', 'false');
      } else {
        guestLockEl.removeAttribute('hidden');
        guestLockEl.style.display = 'flex';
        guestLockEl.setAttribute('data-guest-locked', 'true');
        matmidControlsEl.setAttribute('hidden', '');
        matmidControlsEl.style.display = 'none';
      }
    }
    if (flycardToggleWrap) {
      const hasFc = isAuthedProfile && Boolean(state.profile && state.profile.has_flycard);
      flycardToggleWrap.querySelectorAll('[data-flycard-choice]').forEach((btn) => {
        const isTrueBtn = btn.getAttribute('data-flycard-choice') === 'true';
        const isActive = isTrueBtn === hasFc;
        btn.classList.toggle('is-active', isActive);
        btn.setAttribute('aria-checked', isActive ? 'true' : 'false');
        btn.disabled = !isAuthedProfile;
      });
    }
    if (matmidPointsInput) {
      const balVal = isAuthedProfile
        ? Math.max(0, Math.round(Number((state.profile && state.profile.matmid_points_balance) || 0)))
        : 0;
      matmidPointsInput.disabled = !isAuthedProfile;
      if (document.activeElement !== matmidPointsInput) {
        matmidPointsInput.value = String(balVal);
      }
      if (clearMatmidBtn) {
        if (isAuthedProfile && balVal > 0) {
          clearMatmidBtn.removeAttribute('hidden');
          clearMatmidBtn.style.display = 'inline-flex';
        } else {
          clearMatmidBtn.setAttribute('hidden', '');
          clearMatmidBtn.style.display = 'none';
        }
      }
    }

    syncHouseholdDisplaySummary();
    syncSearchDirtyState();

    const childrenContainer = document.getElementById('children-list-container');
    if (childrenContainer) {
      const isOptionalMode = state.dateSelectionMode === 'SPECIFIC_DATES';
      if (!state.profile.children || state.profile.children.length === 0) {
        const emptyHint = isHe
          ? 'ללא ילדים — נתאים את החופשות לחגי המשק ולימי חופש מהעבודה. לחצו + למעלה כדי להוסיף ילדים ולתכנן לפי גילאי הילדים.'
          : 'No children added — optimizing around public holidays and workdays off. Tap + above to add children and switch to family planning.';
        childrenContainer.innerHTML = `<p class="children-empty-hint">${escapeHtml(emptyHint)}</p>`;
        return;
      }
      childrenContainer.innerHTML = state.profile.children
        .map((child, idx) => {
          const fwOptions = MOE_FRAMEWORKS.map((fw) => {
            const currentFw = child.framework_type === null ? '' : String(child.framework_type || '');
            const selected = currentFw === fw.value ? 'selected' : '';
            const label = isHe ? fw.labelHe : fw.labelEn;
            return `<option value="${escapeHtml(fw.value)}" ${selected}>${escapeHtml(label)}</option>`;
          }).join('');
          return `
            <div class="compact-profile-item">
              <div class="compact-item-top">
                <span class="compact-item-title">🧒 ${escapeHtml(formatGenericChildTitle(idx))} · <span class="compact-item-sub compact-item-sub-text">${escapeHtml(classifyFareByAge(child.child_age_years))}</span></span>
                <button type="button" class="btn-secondary btn-remove-inline" data-remove-child="${idx}">${isHe ? 'הסר' : 'Remove'}</button>
              </div>
              <div class="form-grid form-grid-2">
                <div class="form-field">
                  <label>${isHe ? 'גיל (0–18):' : 'Age (0–18):'}</label>
                  <input type="number" min="0" max="18" value="${escapeHtml(child.child_age_years)}" data-child-age="${idx}" dir="ltr" />
                </div>
                <div class="form-field">
                  <label>${isHe ? 'מסגרת (' + (isOptionalMode ? 'אופציונלי / Optional' : 'משרד החינוך') + '):' : 'Framework (' + (isOptionalMode ? 'Optional' : 'MoE Calendar') + '):'}</label>
                  <select data-child-fw="${idx}">
                    ${fwOptions}
                  </select>
                </div>
              </div>
            </div>
          `;
        })
        .join('');
    }
  }

  const FRAMEWORK_SHORT_LABELS_HE = {
    DAYCARE_SUPERVISED: 'מעונות יום (0–3)',
    MUNICIPAL_GAN: 'גני ילדים',
    ELEMENTARY_1_3: 'יסודי (א׳–ג׳)',
    ELEMENTARY_4_6: 'יסודי (ד׳–ו׳)',
    MIDDLE_SCHOOL_7_9: 'חטיבת ביניים (ז׳–ט׳)',
    HIGH_SCHOOL_10_12: 'תיכון (י׳–י״ב)',
    SPECIAL_ED: 'חינוך מיוחד',
    RELIGIOUS_HAREDI: 'ממ״ד / חרדי'
  };

  const FRAMEWORK_SHORT_LABELS_EN = {
    DAYCARE_SUPERVISED: 'Daycare (0–3)',
    MUNICIPAL_GAN: 'Kindergarten',
    ELEMENTARY_1_3: 'Elementary (1–3)',
    ELEMENTARY_4_6: 'Elementary (4–6)',
    MIDDLE_SCHOOL_7_9: 'Middle School (7–9)',
    HIGH_SCHOOL_10_12: 'High School (10–12)',
    SPECIAL_ED: 'Special Ed',
    RELIGIOUS_HAREDI: 'Religious / Haredi'
  };

  function formatGroupedFrameworksLabel(frameworkCodes) {
    const isHe = state.locale === 'he';
    const labelsMap = isHe ? FRAMEWORK_SHORT_LABELS_HE : FRAMEWORK_SHORT_LABELS_EN;
    const uniqueCodes = Array.from(new Set(frameworkCodes));
    if (uniqueCodes.length >= 8) {
      return isHe ? 'כל מסגרות החינוך' : 'All Educational Frameworks';
    }
    return uniqueCodes.map((code) => labelsMap[code] || code).join(' · ');
  }

  function renderCalendarTable() {
    const tbody = document.getElementById('moe-calendar-tbody');
    const syncBadge = document.getElementById('calendar-sync-badge');
    if (!tbody) return;
    const isHe = state.locale === 'he';
    const isWp = isWorkplaceModeProfile(state.profile);
    if (!state.calendarData) {
      tbody.innerHTML = '';
      if (syncBadge) {
        if (isWp) {
          const fallbackSy = inferSchoolYearForIso(getReferenceToday());
          const wpLabel = isHe ? 'לוח חגים ומועדים במשק' : 'Statutory Workplace Calendar';
          syncBadge.innerHTML = `<span class="num" dir="ltr">${escapeHtml(fallbackSy)}</span> | ${escapeHtml(wpLabel)}`;
        } else {
          syncBadge.textContent = '';
        }
      }
      return;
    }

    if (syncBadge) {
      if (isWp) {
        const wpLabel = isHe ? 'לוח חגים ומועדים במשק' : 'Statutory Workplace Calendar';
        syncBadge.innerHTML = `<span class="num" dir="ltr">${escapeHtml(state.calendarData.school_year)}</span> | ${escapeHtml(wpLabel)}`;
      } else {
        const syncSourceLabel = state.calendarData.calendar_sync_source === 'OFFICIAL_MOE_CIRCULAR'
          ? (isHe ? 'חוזר מנכ״ל משרד החינוך' : 'Official MoE Circular')
          : state.calendarData.calendar_sync_source;
        // School year stays in the telemetry face; the worded source label renders in the body face
        syncBadge.innerHTML = `<span class="num" dir="ltr">${escapeHtml(state.calendarData.school_year)}</span> | ${escapeHtml(syncSourceLabel)}`;
      }
    }

    const windows = state.calendarData.windows || [];
    const groupedMap = new Map();

    windows.forEach((w) => {
      const resumeDate = w.resumes_on_date || w.school_resume_date || w.resume_date || w.end_date || '';
      const nitzFlag = Boolean(w.is_covered_by_nitzanim);
      const nitzStart = w.nitzanim_start_date || '';
      const nitzEnd = w.nitzanim_end_date || '';
      const groupKey = `${w.holiday_code}::${w.start_date}::${w.end_date}::${resumeDate}::${nitzFlag}::${nitzStart}::${nitzEnd}`;

      if (!groupedMap.has(groupKey)) {
        groupedMap.set(groupKey, {
          holiday_code: w.holiday_code || '',
          holiday_name_he: w.holiday_name_he,
          holiday_name_en: w.holiday_name_en || w.holiday_name_he,
          start_date: w.start_date,
          end_date: w.end_date,
          resume_date: resumeDate,
          total_calendar_days: w.total_calendar_days || w.calendar_days_count,
          is_covered_by_nitzanim: nitzFlag,
          nitzanim_start_date: nitzStart,
          nitzanim_end_date: nitzEnd,
          frameworks: []
        });
      }
      const group = groupedMap.get(groupKey);
      if (!group.frameworks.includes(w.framework_type)) {
        group.frameworks.push(w.framework_type);
      }
    });

    const groupedRows = Array.from(groupedMap.values());

    tbody.innerHTML = groupedRows
      .map((g) => {
        // Same wording as before; each date is an unbreakable token so the badge wraps between words, never inside a date
        const nitzBadge = g.is_covered_by_nitzanim
          ? `<span class="badge-camp">${isHe ? 'קייטנת ניצנים' : 'Nitzanim'} (<span class="cal-nowrap">${escapeHtml(g.nitzanim_start_date)}</span> ${isHe ? 'עד' : 'to'} <span class="cal-nowrap">${escapeHtml(g.nitzanim_end_date)}</span>)</span>`
          : `<span class="badge-vacation">${isHe ? 'חופשה מלאה' : 'Full Vacation'}</span>`;
        const daysCount =
          g.total_calendar_days ||
          Math.max(1, Math.round((new Date(g.end_date) - new Date(g.start_date)) / 86400000) + 1);
        const fwLabel = formatGroupedFrameworksLabel(g.frameworks);
        const holidayTitle = isHe ? g.holiday_name_he : g.holiday_name_en;
        const lblHoliday = isHe ? 'חג / חופשה' : 'Holiday';
        const lblFw = isHe ? 'מסגרת חינוכית' : 'Frameworks';
        const lblStart = isHe ? 'תחילת חופשה' : 'Starts';
        const lblEnd = isHe ? 'סיום חופשה' : 'Ends';
        const lblResume = isHe ? 'חזרה ללימודים' : 'Resumes';
        const lblDays = isHe ? 'ימים' : 'Days';
        const lblCamp = isHe ? 'קייטנת ניצנים' : 'Nitzanim';
        const searchBtnTxt = isHe ? 'חפש טיסות בחג זה' : 'Search flights for this holiday';
        return `
          <tr>
            <td class="sticky-col" data-label="${escapeHtml(lblHoliday)}">${escapeHtml(holidayTitle)}</td>
            <td class="cal-cell-fw" data-label="${escapeHtml(lblFw)}"><span style="font-weight: 600; color: var(--text-primary); white-space: normal;">${escapeHtml(fwLabel)}</span></td>
            <td dir="ltr" data-label="${escapeHtml(lblStart)}">${escapeHtml(g.start_date)}</td>
            <td dir="ltr" data-label="${escapeHtml(lblEnd)}">${escapeHtml(g.end_date)}</td>
            <td dir="ltr" data-label="${escapeHtml(lblResume)}">${escapeHtml(g.resume_date)}</td>
            <td class="cal-cell-days" dir="ltr" data-label="${escapeHtml(lblDays)}">${escapeHtml(daysCount)}</td>
            <td class="cal-cell-camp" data-label="${escapeHtml(lblCamp)}">${nitzBadge}</td>
            <td class="cal-cell-action" data-label="">
              <button
                type="button"
                class="btn-holiday-direct-search"
                data-search-holiday-code="${escapeHtml(g.holiday_code || '')}"
                data-search-start="${escapeHtml(g.start_date || '')}"
                data-search-end="${escapeHtml(g.end_date || '')}"
              >${escapeHtml(searchBtnTxt)}</button>
            </td>
          </tr>
        `;
      })
      .join('');
  }

  function renderWorkplaceCalendarTable() {
    const tbody = document.getElementById('workplace-calendar-tbody');
    if (!tbody) return;
    const isHe = state.locale === 'he';
    const currentSy =
      (state.calendarData && state.calendarData.school_year) ||
      inferSchoolYearForIso(getReferenceToday());
    const rows =
      state.calendarData &&
      Array.isArray(state.calendarData.workplace_holidays) &&
      state.calendarData.workplace_holidays.length > 0
        ? state.calendarData.workplace_holidays
        : projectWorkplaceHolidaysClient(currentSy);

    const lblHoliday = isHe ? 'חג / מועד' : 'Holiday';
    const lblDates = isHe ? 'תאריכים' : 'Dates';
    const lblDays = isHe ? 'ימים' : 'Days';
    const lblCost = isHe ? 'חופשת עבודה' : 'Workday Cost';

    tbody.innerHTML = rows
      .map((r) => {
        const isOfficial = String(r.workplace_status || '') === 'OFFICIAL_HOLIDAY';
        const rateStr = isOfficial ? '0' : '0.5';
        const badgeCls = isOfficial ? 'badge-vacation' : 'badge-camp';
        const badgeTxt = isHe
          ? (r.status_badge_he || (isOfficial ? 'שבתון · 0 ימי חופש' : 'חול המועד · 0.5 יום'))
          : (r.status_badge_en || (isOfficial ? 'Holiday · 0d' : 'Chol HaMoed · 0.5d'));
        const startStr = String(r.start_date || '');
        const endStr = String(r.end_date || '');
        const datesHtml =
          startStr === endStr
            ? `<span class="work-cell-val"><span class="cal-nowrap">${escapeHtml(startStr)}</span></span>`
            : `<span class="work-cell-val"><span class="cal-nowrap">${escapeHtml(startStr)}</span> – <span class="cal-nowrap">${escapeHtml(endStr)}</span></span>`;
        const calDays =
          r.calendar_days || Math.max(1, diffDaysIso(startStr, endStr) + 1);
        const titleTxt = isHe ? (r.name_he || r.holiday_code) : (r.name_en || r.name_he || r.holiday_code);
        const searchBtnTxt = isHe ? 'חפש טיסות בחג זה' : 'Search flights for this holiday';
        return `
          <tr data-workday-rate="${rateStr}" data-holiday-code="${escapeHtml(r.holiday_code || '')}">
            <td class="work-col-title" data-label="${escapeHtml(lblHoliday)}">${escapeHtml(titleTxt)}</td>
            <td dir="ltr" data-label="${escapeHtml(lblDates)}">${datesHtml}</td>
            <td dir="ltr" data-label="${escapeHtml(lblDays)}"><span class="work-cell-val">${escapeHtml(calDays)}</span></td>
            <td data-label="${escapeHtml(lblCost)}"><span class="${badgeCls}">${escapeHtml(badgeTxt)}</span></td>
            <td class="cal-cell-action" data-label="">
              <button
                type="button"
                class="btn-holiday-direct-search"
                data-search-holiday-code="${escapeHtml(r.holiday_code || '')}"
                data-search-start="${escapeHtml(startStr)}"
                data-search-end="${escapeHtml(endStr)}"
              >${escapeHtml(searchBtnTxt)}</button>
            </td>
          </tr>
        `;
      })
      .join('');

    const bridgesNoteEl = document.getElementById('workplace-calendar-bridges-note');
    if (bridgesNoteEl) {
      const isWp = isWorkplaceModeProfile(state.profile);
      if (!isWp) {
        bridgesNoteEl.hidden = true;
        bridgesNoteEl.style.display = 'none';
        bridgesNoteEl.innerHTML = '';
      } else {
        const cat = getActiveWorkplaceCatalog();
        const megaGrp = (cat.holiday_groups || []).find((g) => g.group_id === 'MEGA_BRIDGES');
        const megaList = (megaGrp && megaGrp.items) || [];
        const megaSummary = megaList
          .map((m) => `<strong>${escapeHtml(isHe ? m.name_he : m.name_en)}</strong> (${escapeHtml(m.recommended_min_nights)}–${escapeHtml(m.recommended_max_nights)} ${isHe ? 'לילות' : 'nights'})`)
          .join(' · ');
        bridgesNoteEl.innerHTML = `
          <div class="bridges-note-title">
            ${isHe ? '🌉 מגה-חופשות ואיחודי חגים בולטים:' : '🌉 Highlighted Mega-Vacations & Holiday Bridges:'}
          </div>
          <div class="bridges-note-body">${megaSummary}</div>
        `;
        bridgesNoteEl.hidden = false;
        bridgesNoteEl.style.display = 'block';
      }
    }
  }

  const GOOGLE_FLIGHTS_PLACE_NAMES = {
    TLV: 'Tel Aviv',
    ATH: 'Athens',
    LCA: 'Larnaca',
    RHO: 'Rhodes',
    PFO: 'Paphos',
    TBS: 'Tbilisi',
    ROM: 'Rome',
    FCO: 'Rome',
    MIL: 'Milan',
    MXP: 'Milan',
    VIE: 'Vienna',
    BUD: 'Budapest',
    PRG: 'Prague',
    BER: 'Berlin',
    MUC: 'Munich',
    LON: 'London',
    LHR: 'London Heathrow',
    LTN: 'London',
    PAR: 'Paris',
    CDG: 'Paris Charles de Gaulle',
    MAD: 'Madrid',
    BCN: 'Barcelona',
    AMS: 'Amsterdam',
    BKK: 'Bangkok',
    TYO: 'Tokyo Narita',
    NRT: 'Tokyo Narita',
    HKT: 'HKT',
    NYC: 'New York JFK',
    JFK: 'New York JFK',
    EWR: 'Newark',
    MIA: 'Miami',
    FLL: 'Fort Lauderdale',
    HER: 'Heraklion',
    SKG: 'Thessaloniki',
    CFU: 'Corfu',
    EFL: 'Kefalonia',
    JTR: 'Santorini',
    BUS: 'Batumi',
    TIV: 'Tivat',
    BEG: 'Belgrade',
    OTP: 'Bucharest',
    SOF: 'Sofia',
    WAW: 'Warsaw',
    KRK: 'Krakow',
    VCE: 'Venice',
    GVA: 'Geneva',
    ZRH: 'Zurich',
    FRA: 'Frankfurt am Main',
    LIS: 'Lisbon',
    OPO: 'Porto',
    NCE: 'NCE',
    LYS: 'Lyon',
    BSL: 'Basel',
    SZG: 'Salzburg',
    TIA: 'Tirana',
    NAP: 'Naples',
    VRN: 'Verona',
    JMK: 'Mykonos',
    PVK: 'Preveza',
    DBV: 'Dubrovnik',
    ZAG: 'Zagreb',
    LJU: 'Ljubljana',
    RMO: 'Chisinau',
    KIV: 'Chisinau',
    SEZ: 'Seychelles',
    DXB: 'Dubai',
    LAX: 'Los Angeles',
    BOS: 'Boston',
    EZE: 'Buenos Aires',
    CAG: 'Cagliari',
    CPH: 'Copenhagen',
    LAS: 'Las Vegas',
    RAK: 'Marrakech',
    MRS: 'Marseille',
    DME: 'Moscow',
    SFO: 'San Francisco',
    ICN: 'Seoul',
    VAR: 'Varna'
  };

  function resolveGoogleFlightsPlace(iataCode, fallbackCityEn) {
    const code = String(iataCode || 'TLV').trim().toUpperCase();
    if (GOOGLE_FLIGHTS_PLACE_NAMES[code]) {
      return GOOGLE_FLIGHTS_PLACE_NAMES[code];
    }
    if (fallbackCityEn) {
      const cleaned = String(fallbackCityEn).split('(')[0].trim();
      if (cleaned) return cleaned;
    }
    return code;
  }

  function resolveGoogleFlightsCabinPhrase(primaryCabin) {
    const normCabin = String(primaryCabin || 'ECONOMY').trim().toUpperCase();
    if (normCabin === 'BUSINESS') return ' business class';
    if (normCabin === 'PREMIUM') return ' premium economy';
    return '';
  }

  function isItineraryBookableOnElAl(it) {
    if (!it || !it.is_elal_flight) return false;
    const cov = String(it.bonus_direction_coverage || '').trim().toUpperCase();
    const hasAnyServerUrl = Boolean(
      it.elal_google_flights_url ||
        it.booking_deep_link_url ||
        it.elal_google_flights_single_adult_url
    );
    if (cov === 'NONE' && !hasAnyServerUrl) return false;
    return true;
  }

  function resolveElAlBookingUrl(it) {
    if (!isItineraryBookableOnElAl(it)) return null;
    const serverGfUrl = String(it.elal_google_flights_url || '').trim();
    if (
      serverGfUrl.startsWith('https://www.google.com/travel/flights') &&
      !serverGfUrl.includes('nonstop+on+EL+AL') &&
      !serverGfUrl.includes('nonstop%20on%20EL%20AL')
    ) {
      return serverGfUrl;
    }

    // Client-side builder using verified Google Flights destination names
    const orig = String(it.origin_iata || 'TLV').toUpperCase();
    const dest = String(it.destination_iata || 'FCO').toUpperCase();
    const retOrig = String(it.return_origin_iata || dest).toUpperCase();
    const dirInfo = resolveBonusDirectionInfo(it);
    if (dirInfo.coverage === 'OUTBOUND_ONLY') {
      return buildElAlGoogleFlightsOneWayUrl(
        orig,
        dest,
        it.destination_city_en,
        it.departure_date || it.flight_date,
        it.primary_cabin,
        false
      );
    }
    if (dirInfo.coverage === 'INBOUND_ONLY') {
      return buildElAlGoogleFlightsOneWayUrl(
        retOrig,
        orig,
        null,
        it.return_date || it.flight_date,
        it.primary_cabin,
        false
      );
    }
    const origPlace = resolveGoogleFlightsPlace(orig);
    const destPlace = resolveGoogleFlightsPlace(dest, it.destination_city_en);
    const depIso = String(it.departure_date || '2027-04-11');
    const retIso = String(it.return_date || '2027-04-18');
    const cabinPhrase = resolveGoogleFlightsCabinPhrase(it.primary_cabin);

    const prof = state.lastSearchProfile || state.profile || {};
    let adt = Math.max(1, Number(prof.adults_count || 2));
    let chd = 0;
    let inf = 0;
    (prof.children || []).forEach((c) => {
      const age = Number(c.child_age_years ?? 6);
      const pType = String(c.passenger_Current_type || '').toUpperCase();
      if (pType === 'INFANT_LAP' || (!pType && age < 2)) {
        inf += 1;
      } else if (age < 12 || pType === 'CHILD' || pType === 'INFANT_SEAT') {
        chd += 1;
      } else {
        adt += 1;
      }
    });
    inf = Math.min(inf, adt);

    const paxParts = [adt === 1 ? '1 adult' : `${adt} adults`];
    if (chd > 0) paxParts.push(chd === 1 ? '1 child' : `${chd} children`);
    if (inf > 0) paxParts.push(inf === 1 ? '1 infant' : `${inf} infants`);
    const paxPhrase =
      paxParts.length === 1
        ? paxParts[0]
        : paxParts.length === 2
          ? `${paxParts[0]} and ${paxParts[1]}`
          : `${paxParts[0]}, ${paxParts[1]} and ${paxParts[2]}`;

    const qStr =
      retOrig === dest
        ? `Flights to ${destPlace} from ${origPlace} on ${depIso} through ${retIso} with ${paxPhrase}${cabinPhrase} nonstop`
        : `One way flights to ${destPlace} from ${origPlace} on ${depIso} with ${paxPhrase}${cabinPhrase} nonstop`;

    const params = new URLSearchParams();
    params.set('q', qStr);
    params.set('curr', 'USD');
    params.set('gl', 'IL');
    params.set('hl', 'en');
    return `https://www.google.com/travel/flights?${params.toString()}`;
  }

  function resolveElAlSingleAdultGoogleFlightsUrl(it) {
    if (!isItineraryBookableOnElAl(it)) return null;
    const serverSingleUrl = String(it.elal_google_flights_single_adult_url || '').trim();
    if (
      serverSingleUrl.startsWith('https://www.google.com/travel/flights') &&
      !serverSingleUrl.includes('nonstop+on+EL+AL') &&
      !serverSingleUrl.includes('nonstop%20on%20EL%20AL')
    ) {
      return serverSingleUrl;
    }

    const orig = String(it.origin_iata || 'TLV').toUpperCase();
    const dest = String(it.destination_iata || 'FCO').toUpperCase();
    const retOrig = String(it.return_origin_iata || dest).toUpperCase();
    const dirInfo = resolveBonusDirectionInfo(it);
    if (dirInfo.coverage === 'OUTBOUND_ONLY') {
      return buildElAlGoogleFlightsOneWayUrl(
        orig,
        dest,
        it.destination_city_en,
        it.departure_date || it.flight_date,
        it.primary_cabin,
        true
      );
    }
    if (dirInfo.coverage === 'INBOUND_ONLY') {
      return buildElAlGoogleFlightsOneWayUrl(
        retOrig,
        orig,
        null,
        it.return_date || it.flight_date,
        it.primary_cabin,
        true
      );
    }
    const origPlace = resolveGoogleFlightsPlace(orig);
    const destPlace = resolveGoogleFlightsPlace(dest, it.destination_city_en);
    const depIso = String(it.departure_date || '2027-04-11');
    const retIso = String(it.return_date || '2027-04-18');
    const cabinPhrase = resolveGoogleFlightsCabinPhrase(it.primary_cabin);

    const qStr =
      retOrig === dest
        ? `Flights to ${destPlace} from ${origPlace} on ${depIso} through ${retIso} with 1 adult${cabinPhrase} nonstop`
        : `One way flights to ${destPlace} from ${origPlace} on ${depIso} with 1 adult${cabinPhrase} nonstop`;

    const params = new URLSearchParams();
    params.set('q', qStr);
    params.set('curr', 'USD');
    params.set('gl', 'IL');
    params.set('hl', 'en');
    return `https://www.google.com/travel/flights?${params.toString()}`;
  }

  function buildElAlGoogleFlightsPaxPhrase(singleAdultOnly) {
    if (singleAdultOnly) return '1 adult';
    const prof = state.lastSearchProfile || state.profile || {};
    let adt = Math.max(1, Number(prof.adults_count || 2));
    let chd = 0;
    let inf = 0;
    (prof.children || []).forEach((c) => {
      const age = Number(c.child_age_years ?? 6);
      const pType = String(c.passenger_Current_type || '').toUpperCase();
      if (pType === 'INFANT_LAP' || (!pType && age < 2)) {
        inf += 1;
      } else if (age < 12 || pType === 'CHILD' || pType === 'INFANT_SEAT') {
        chd += 1;
      } else {
        adt += 1;
      }
    });
    inf = Math.min(inf, adt);
    const paxParts = [adt === 1 ? '1 adult' : `${adt} adults`];
    if (chd > 0) paxParts.push(chd === 1 ? '1 child' : `${chd} children`);
    if (inf > 0) paxParts.push(inf === 1 ? '1 infant' : `${inf} infants`);
    if (paxParts.length === 1) return paxParts[0];
    if (paxParts.length === 2) return `${paxParts[0]} and ${paxParts[1]}`;
    return `${paxParts[0]}, ${paxParts[1]} and ${paxParts[2]}`;
  }

  function buildElAlGoogleFlightsOneWayUrl(fromIata, toIata, toCityEn, flightDateIso, primaryCabin, singleAdultOnly) {
    const fromCode = String(fromIata || 'TLV').trim().toUpperCase();
    const toCode = String(toIata || 'FCO').trim().toUpperCase();
    const fromPlace = resolveGoogleFlightsPlace(fromCode);
    const toPlace = resolveGoogleFlightsPlace(toCode, toCityEn);
    const dateIso = String(flightDateIso || '').trim();
    const cabinPhrase = resolveGoogleFlightsCabinPhrase(primaryCabin);
    const paxPhrase = buildElAlGoogleFlightsPaxPhrase(Boolean(singleAdultOnly));
    const dateClause = dateIso ? ` on ${dateIso}` : '';
    const qStr = `One way flights to ${toPlace} from ${fromPlace}${dateClause} with ${paxPhrase}${cabinPhrase} nonstop`;
    const params = new URLSearchParams();
    params.set('q', qStr);
    params.set('curr', 'USD');
    params.set('gl', 'IL');
    params.set('hl', 'en');
    return `https://www.google.com/travel/flights?${params.toString()}`;
  }

  function isOneWayAwardItinerary(it, ap) {
    const pricing =
      ap && typeof ap === 'object'
        ? ap
        : it && it.elal_award_pricing && typeof it.elal_award_pricing === 'object'
          ? it.elal_award_pricing
          : null;
    const bonusCov = String((it && it.bonus_direction_coverage) || '').trim().toUpperCase();
    return Boolean(
      (it && it.is_one_way) ||
        String((pricing && pricing.basis) || '').trim().toUpperCase() === 'ONE_WAY' ||
        bonusCov === 'OUTBOUND_ONLY' ||
        bonusCov === 'INBOUND_ONLY'
    );
  }

  function resolveTuesdayDealDirectBookingContext(it, direction) {
    const info =
      typeof getEffectiveTuesdayStatus === 'function' ? getEffectiveTuesdayStatus() : null;
    const rawUrl = String((info && info.deal_url) || DEFAULT_TUESDAY_DEAL_URL || '').trim();
    const dealUrl = /^https:\/\/(www\.)?elal\.com\//i.test(rawUrl)
      ? rawUrl
      : DEFAULT_TUESDAY_DEAL_URL;
    const discountPct = Number((info && info.deal && info.deal.discount_pct) || 50);

    const ap =
      it && it.elal_award_pricing && typeof it.elal_award_pricing === 'object'
        ? it.elal_award_pricing
        : null;
    if (isOneWayAwardItinerary(it, ap)) {
      return {
        isTuesdayDeal: false,
        useTuesdayDirect: false,
        coverage: 'NONE',
        dealUrl,
        discountPct,
      };
    }

    const outTue = Boolean(ap && ap.outbound_leg && ap.outbound_leg.tuesday_deal_applied);
    const inTue = Boolean(ap && ap.inbound_leg && ap.inbound_leg.tuesday_deal_applied);
    const anyTue = Boolean(ap && (ap.tuesday_deal_applied || outTue || inTue));
    let legTue = anyTue;
    if (direction === 'outbound') {
      legTue = outTue || (anyTue && !(ap && ap.outbound_leg));
    } else if (direction === 'inbound') {
      legTue = inTue || (anyTue && !(ap && ap.inbound_leg));
    }
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    const tier = String((ap && ap.active_rate_tier) || 'MATMID').trim().toUpperCase();
    const isRegularMatmidAuthed = isAuthed && tier === 'MATMID';
    const useTuesdayDirect = Boolean(legTue && !isRegularMatmidAuthed);

    let coverage = 'NONE';
    if (!direction && ap && ap.outbound_leg && ap.inbound_leg) {
      if (outTue && inTue) coverage = 'BOTH';
      else if (outTue) coverage = 'OUTBOUND_ONLY';
      else if (inTue) coverage = 'INBOUND_ONLY';
    } else if (legTue) {
      coverage = 'SINGLE';
    }

    return {
      isTuesdayDeal: legTue,
      useTuesdayDirect,
      coverage,
      dealUrl,
      discountPct,
    };
  }

  function resolveElAlDirectionalBookingUrl(it, direction, singleAdultOnly) {
    if (!isItineraryBookableOnElAl(it)) return null;
    const tuesdayCtx = resolveTuesdayDealDirectBookingContext(it, direction);
    if (tuesdayCtx.useTuesdayDirect) {
      return tuesdayCtx.dealUrl;
    }
    const dirInfo = resolveBonusDirectionInfo(it);
    if (dirInfo.coverage === 'OUTBOUND_ONLY' || dirInfo.coverage === 'INBOUND_ONLY') {
      return singleAdultOnly ? resolveElAlSingleAdultGoogleFlightsUrl(it) : resolveElAlBookingUrl(it);
    }
    const orig = String(it.origin_iata || 'TLV').trim().toUpperCase();
    const dest = String(it.destination_iata || '').trim().toUpperCase();
    const retOrig = String(it.return_origin_iata || dest).trim().toUpperCase();
    const isOpenJaw = Boolean(dest && retOrig && retOrig !== dest);
    if (!isOpenJaw || (direction !== 'outbound' && direction !== 'inbound')) {
      return singleAdultOnly ? resolveElAlSingleAdultGoogleFlightsUrl(it) : resolveElAlBookingUrl(it);
    }
    if (direction === 'inbound') {
      return buildElAlGoogleFlightsOneWayUrl(
        retOrig,
        orig,
        null,
        it.return_date,
        it.primary_cabin,
        singleAdultOnly
      );
    }
    return buildElAlGoogleFlightsOneWayUrl(
      orig,
      dest,
      it.destination_city_en,
      it.departure_date,
      it.primary_cabin,
      singleAdultOnly
    );
  }

  function formatHandoffCabinLabel(primaryCabin, isHe) {
    const code = String(primaryCabin || 'ECONOMY').trim().toUpperCase();
    if (code === 'BUSINESS') return isHe ? 'עסקים' : 'Business';
    if (code === 'PREMIUM') return isHe ? 'פרימיום' : 'Premium';
    return isHe ? 'תיירים' : 'Economy';
  }

  function renderHandoffLegCoupon(directionKey, lane, leg, fromIata, toIata, isHe) {
    const hasBonus = Boolean(lane && lane.hasBonus);
    const seatsNum = hasBonus ? Math.max(1, Number(lane.seats || 1)) : 0;
    const twoPlus = Boolean(hasBonus && lane.twoPlus);
    const eyebrowText =
      directionKey === 'outbound'
        ? (isHe ? 'הלוך' : 'Outbound')
        : (isHe ? 'חזור' : 'Return');

    let seatsHtml = '';
    if (!hasBonus) {
      seatsHtml = `<span class="handoff-leg-empty">${isHe ? 'ללא בונוס' : 'No bonus'}</span>`;
    } else if (twoPlus) {
      seatsHtml = `<span class="handoff-leg-count" dir="ltr">2+</span> <span class="handoff-leg-unit">${isHe ? 'מושבי בונוס' : 'bonus seats'}</span>`;
    } else if (seatsNum === 1) {
      seatsHtml = isHe
        ? `<span class="handoff-leg-unit">מושב בונוס</span> <span class="handoff-leg-count" dir="ltr">1</span>`
        : `<span class="handoff-leg-count" dir="ltr">1</span> <span class="handoff-leg-unit">bonus seat</span>`;
    } else {
      seatsHtml = `<span class="handoff-leg-count" dir="ltr">${seatsNum}</span> <span class="handoff-leg-unit">${isHe ? 'מושבי בונוס' : 'bonus seats'}</span>`;
    }

    const fn = leg && leg.flight_number ? String(leg.flight_number).trim() : '';
    let flightHtml = '';
    if (!hasBonus || !fn || fn === 'LY_CASH') {
      const commercialLabel = isHe ? 'טיסה מסחרית (ללא בונוס)' : 'Commercial flight (no bonus)';
      flightHtml = `<span class="handoff-leg-flight handoff-leg-flight-commercial">${escapeHtml(commercialLabel)}</span>`;
    } else {
      const depT = leg.departure_time_local ? String(leg.departure_time_local).slice(0, 5) : '';
      const arrT = leg.arrival_time_local ? String(leg.arrival_time_local).slice(0, 5) : '';
      const timeRange = depT && arrT ? `${depT}–${arrT}` : depT;
      flightHtml = timeRange
        ? `<span class="handoff-leg-flight" dir="ltr"><span class="handoff-flight-num">${escapeHtml(fn)}</span><span class="handoff-flight-sep" aria-hidden="true"> · </span><span class="handoff-flight-times">${escapeHtml(timeRange)}</span></span>`
        : `<span class="handoff-leg-flight" dir="ltr"><span class="handoff-flight-num">${escapeHtml(fn)}</span></span>`;
    }

    return `
      <div class="handoff-leg" data-handoff-leg="${directionKey}" data-has-bonus="${hasBonus ? 'true' : 'false'}">
        <div class="handoff-leg-top">
          <span class="handoff-leg-eyebrow">${escapeHtml(eyebrowText)}</span>
          <span class="handoff-leg-route" dir="ltr">${escapeHtml(fromIata)} → ${escapeHtml(toIata)}</span>
        </div>
        <div class="handoff-leg-seats" data-seats="${seatsNum}" data-two-plus="${twoPlus ? 'true' : 'false'}">
          ${seatsHtml}
        </div>
        ${flightHtml}
      </div>
    `;
  }

  function renderBookingHandoffModalContent() {
    const bodyEl = document.getElementById('booking-handoff-body');
    const ctaGroupEl = document.getElementById('booking-handoff-cta-group');
    const proposal = state.bookingHandoffProposal;
    if (!bodyEl || !ctaGroupEl || !proposal) return;

    const isHe = state.locale === 'he';
    const it = proposal.itinerary || {};
    const dirInfo = resolveBonusDirectionInfo(it);
    const ow = resolveOneWayState(proposal, it, dirInfo);
    const cardProfile = state.lastSearchProfile || state.profile || {};
    const paxInfo = buildHouseholdPassengerSummary(cardProfile, it, isHe);
    const seatedCount = Math.max(1, Number(paxInfo.seatedCount || 1));
    const totalTravelers = Math.max(seatedCount, Number(paxInfo.totalTravelers || seatedCount));

    const orig = String(it.origin_iata || 'TLV').trim().toUpperCase();
    const dest = String(it.destination_iata || 'FCO').trim().toUpperCase();
    const retOrig = String(it.return_origin_iata || dest).trim().toUpperCase();
    const isOpenJaw = !ow.isOneWay && retOrig !== dest;
    const isDegradedOpenJawInbound = Boolean(ow.isInboundOnly && retOrig && retOrig !== dest);
    const effectiveOwDest = isDegradedOpenJawInbound ? retOrig : dest;
    const destIcon =
      DESTINATION_ICONS[effectiveOwDest] ||
      DESTINATION_ICONS[CARD_AIRPORT_TO_METRO[effectiveOwDest]] ||
      '✈️';
    const cityTitle = isDegradedOpenJawInbound
      ? resolveLocalizedCityShortName(effectiveOwDest, '', '', isHe)
      : (isHe
          ? (it.destination_city_he || dest)
          : (it.destination_city_en || dest));
    const depIso = String(it.departure_date || '');
    const retIso = String(it.return_date || '');
    const nightsNum = ow.isOneWay ? 0 : Math.max(1, Number(it.trip_nights || 1));
    const nightsText = ow.isOneWay
      ? (isHe ? 'כיוון אחד' : 'One way')
      : formatNightsLabel(nightsNum, isHe);
    const cabinText = formatHandoffCabinLabel(it.primary_cabin, isHe);

    const routeDisplay = ow.isOutboundOnly
      ? `${orig} → ${dest}`
      : ow.isInboundOnly
        ? `${retOrig} → ${orig}`
        : isOpenJaw
          ? `${orig} → ${dest} / ${retOrig} → ${orig}`
          : `${orig} ⇄ ${dest}`;
    const openJawBadgeHtml = isOpenJaw
      ? `<span class="handoff-openjaw-tag">${isHe ? 'מסלול משולב' : 'Open-jaw'}</span>`
      : '';

    const directionStatement = formatBonusDirectionStatement(dirInfo.coverage, isHe);
    const coveragePillCls =
      dirInfo.coverage === 'BOTH_DIRECTIONS'
        ? 'handoff-coverage-pill'
        : 'handoff-coverage-pill handoff-coverage-pill-partial';

    const outLeg = (it.outbound_legs && it.outbound_legs[0]) || null;
    const inLeg = (it.inbound_legs && it.inbound_legs[0]) || null;
    const outCouponHtml = renderHandoffLegCoupon('outbound', dirInfo.outbound, outLeg, orig, dest, isHe);
    const inCouponHtml = renderHandoffLegCoupon('inbound', dirInfo.inbound, inLeg, retOrig, orig, isHe);
    const oneWayNote = ow.isOutboundOnly
      ? (isHe
          ? 'אין כרטיס בונוס בחזור — את טיסת החזור ניתן להזמין בנפרד בתאריך לבחירתך.'
          : 'No return bonus flight — book your return leg separately on your preferred dates.')
      : (isHe
          ? 'אין כרטיס בונוס בהלוך — את טיסת ההלוך ניתן להזמין בנפרד בתאריך לבחירתך.'
          : 'No outbound bonus flight — book your outbound leg separately on your preferred dates.');
    const handoffLegsHtml = ow.isOneWay
      ? `
        <div class="handoff-legs-grid is-oneway-single">
          ${ow.isOutboundOnly ? outCouponHtml : inCouponHtml}
        </div>
        <div class="handoff-oneway-note">${escapeHtml(oneWayNote)}</div>
      `
      : `
        <div class="handoff-legs-grid">
          ${outCouponHtml}
          ${inCouponHtml}
        </div>
      `;

    const hasSingleSeatBonus =
      (dirInfo.outbound.hasBonus && !dirInfo.outbound.twoPlus && dirInfo.outbound.seats === 1) ||
      (dirInfo.inbound.hasBonus && !dirInfo.inbound.twoPlus && dirInfo.inbound.seats === 1);
    const warnNeeded = seatedCount > 2 || (seatedCount >= 2 && hasSingleSeatBonus);

    let step3CalloutHtml = '';
    if (seatedCount > 2) {
      const warnText = isHe
        ? `הרכב של ${seatedCount} מושבים: חיפוש לכל הנוסעים יחד עלול להציג 0 אפשרויות בונוס כשיש רק 1–2 מושבי בונוס בטיסה. מומלץ לפתוח עבור נוסע 1 ולהעלות בהדרגה באל על <span class="handoff-seq-mono" dir="ltr">(1 → 2 → 3…)</span> כדי לגלות את מספר המושבים המדויק.`
        : `${seatedCount} seated travelers: searching for all passengers at once can show zero bonus options when only 1–2 bonus seats exist. Open for 1 adult first and increment gradually on EL AL <span class="handoff-seq-mono" dir="ltr">(1 → 2 → 3…)</span> to find the exact count.`;
      step3CalloutHtml = `<div class="handoff-warning-callout" data-handoff-warning="high"><span aria-hidden="true">⚠️</span> <span>${warnText}</span></div>`;
    } else if (seatedCount === 2 && hasSingleSeatBonus) {
      const warnText = isHe
        ? `מושב בונוס 1 בכיוון אחד לפחות: חיפוש ל-2 נוסעים יחד עלול להסתיר את מושב הבונוס הפנוי. מומלץ לפתוח עבור נוסע 1 ולבדוק זמינות <span class="handoff-seq-mono" dir="ltr">(1 → 2)</span> ישירות באל על.`
        : `Only 1 bonus seat on at least one direction: searching for 2 passengers together can hide the open bonus seat. Open for 1 adult first and check availability <span class="handoff-seq-mono" dir="ltr">(1 → 2)</span> on EL AL.`;
      step3CalloutHtml = `<div class="handoff-warning-callout" data-handoff-warning="high"><span aria-hidden="true">⚠️</span> <span>${warnText}</span></div>`;
    } else {
      const tipText = isHe
        ? 'טיפ: גם כשמופיע 2+, הזמינות החיה בהזמנה (במיוחד בסאן דור) עלולה לרדת למושב 1 — התחלה עם נוסע 1 והעלאה הדרגתית באתר אל על <span class="handoff-seq-mono" dir="ltr">(1 → 2)</span> מונעת פספוס מושבי בונוס.'
        : 'Tip: Even when 2+ is shown, live booking availability (especially on Sun d\'Or) can drop to 1 seat — starting with 1 adult and incrementing on EL AL <span class="handoff-seq-mono" dir="ltr">(1 → 2)</span> avoids missing open bonus seats.';
      step3CalloutHtml = `<div class="handoff-warning-callout" data-handoff-warning="info"><span aria-hidden="true">ℹ️</span> <span>${tipText}</span></div>`;
    }

    const handoffDir = ow.isOutboundOnly
      ? 'outbound'
      : ow.isInboundOnly
        ? 'inbound'
        : isOpenJaw && (state.bookingHandoffDirection === 'outbound' || state.bookingHandoffDirection === 'inbound')
          ? state.bookingHandoffDirection
          : null;
    const tuesdayCtx = resolveTuesdayDealDirectBookingContext(it, handoffDir);

    const step1Title = tuesdayCtx.useTuesdayDirect
      ? (isHe
          ? 'עוברים ישירות לעמוד מבצע יום שלישי באתר אל על'
          : `Go directly to EL AL's Tuesday ${tuesdayCtx.discountPct}% Deal page`)
      : (isHe
          ? (ow.isOneWay ? 'עוברים תחילה ל-Google Flights ובוחרים את טיסת הכיוון האחד' : 'עוברים תחילה ל-Google Flights ובוחרים את הטיסות')
          : (ow.isOneWay ? 'Start on Google Flights & pick this one-way EL AL flight' : 'Start on Google Flights & pick the EL AL flights'));
    const step1Body = tuesdayCtx.useTuesdayDirect
      ? (isHe
          ? `הנחת ${tuesdayCtx.discountPct}% הנקודות למחזיקי FLY CARD אינה מופיעה במעבר דרך Google Flights. הכפתור למטה פותח ישירות את עמוד המבצע של אל על — בחרו שם את היעד, התאריכים והטיסות שמופיעות למעלה.`
          : `EL AL's ${tuesdayCtx.discountPct}% FLY CARD points discount does not appear when coming from Google Flights. The button below opens EL AL's promotion page directly — select the destination, dates, and flights shown above.`)
      : (isHe
          ? (ow.isOneWay
              ? 'הכפתור למטה פותח תחילה את Google Flights עם היעד ותאריך טיסת הכיוון האחד ממולאים מראש. בחרו שם את טיסת אל על שמופיעה למעלה והמשיכו דרכה לאתר אל על.'
              : 'הכפתור למטה פותח תחילה את Google Flights עם היעד והתאריכים ממולאים מראש. בחרו שם את טיסות אל על שמופיעות למעלה והמשיכו דרכן לאתר אל על.')
          : (ow.isOneWay
              ? 'The booking button opens Google Flights pre-filled for this one-way flight. Select the EL AL flight shown above and continue to EL AL\'s site.'
              : 'The booking button opens Google Flights pre-filled with your destination and dates. Select the EL AL flights shown above and continue to EL AL\'s site.'));
    let step1TuesdayPartialHtml = '';
    if (
      tuesdayCtx.useTuesdayDirect &&
      (tuesdayCtx.coverage === 'OUTBOUND_ONLY' || tuesdayCtx.coverage === 'INBOUND_ONLY')
    ) {
      const partialTxt = isHe
        ? `שימו לב: הנחת ${tuesdayCtx.discountPct}% שלישי חלה על טיסת ${tuesdayCtx.coverage === 'OUTBOUND_ONLY' ? 'ההלוך' : 'החזור'} בלבד.`
        : `Note: the ${tuesdayCtx.discountPct}% Tuesday discount applies to the ${tuesdayCtx.coverage === 'OUTBOUND_ONLY' ? 'outbound' : 'return'} leg only.`;
      step1TuesdayPartialHtml = `<div class="handoff-tuesday-note" data-handoff-tuesday-partial="${escapeHtml(tuesdayCtx.coverage)}"><span aria-hidden="true">🏷️</span> <span>${escapeHtml(partialTxt)}</span></div>`;
    }

    const step2Title = isHe ? 'התחברו קודם לחשבון הנוסע המתמיד (Login)' : 'Sign in (Login) to your Matmid account first';
    const step2Body = isHe
      ? 'באתר אל על, מושבי הבונוס ותעריפי הנקודות מוצגים רק לאחר התחברות לחשבון המתמיד.'
      : 'On EL AL\'s site, bonus ticket availability and bonus fares only appear after you sign in.';

    const awardFigureTitle = isHe
      ? 'דוגמה להמחשה — כך נראה תא בונוס באתר אל על'
      : 'Example illustration — how a bonus cell looks on EL AL\'s site';
    const awardBonusVerdict = isHe ? '✓ כרטיס בונוס' : '✓ Bonus ticket';
    const awardDynamicVerdict = isHe ? '✕ ללא בונוס' : '✕ Not a bonus';
    const awardDemoCabin = isHe ? 'תיירים' : 'Economy';
    const awardDemoBonusPts = isHe ? '10,200 נקודות' : '10,200 points';
    const awardDemoDynPts = isHe ? '32,400 נקודות' : '32,400 points';
    const awardDemoTaxes = isHe ? '+ מיסים' : '+ taxes';
    const awardPillText = isHe ? 'בונוס זמין' : 'Award available';
    const awardPillDir = isHe ? 'rtl' : 'ltr';
    const awardDynMissingLabel = isHe ? 'ללא תג «בונוס זמין»' : 'No Award available tag';
    const awardFigureCaption = isHe
      ? 'המספרים להמחשה בלבד (בגרסה האנגלית התג נקרא Award available). אין תג? בדרך כלל חסרות נקודות בחשבון, לא התחברתם, או שחיפשתם לכמה נוסעים יחד.'
      : 'Illustrative numbers only. No tag? Usually the account is short on points, you\'re not signed in, or you searched for several travellers at once.';
    const awardTagFigureHtml = `
      <div class="award-tag-figure">
        <div class="award-tag-figure-title">${escapeHtml(awardFigureTitle)}</div>
        <div class="award-tag-cells">
          <div class="award-tag-cell is-bonus">
            <span class="award-tag-verdict is-good">${escapeHtml(awardBonusVerdict)}</span>
            <span class="award-tag-cabin">${escapeHtml(awardDemoCabin)}</span>
            <span class="award-tag-points">${escapeHtml(awardDemoBonusPts)}</span>
            <span class="award-tag-taxes">${escapeHtml(awardDemoTaxes)}</span>
            <span class="award-tag-pill" dir="${awardPillDir}">${escapeHtml(awardPillText)}</span>
          </div>
          <div class="award-tag-cell is-dynamic">
            <span class="award-tag-verdict is-bad">${escapeHtml(awardDynamicVerdict)}</span>
            <span class="award-tag-cabin">${escapeHtml(awardDemoCabin)}</span>
            <span class="award-tag-points is-struck">${escapeHtml(awardDemoDynPts)}</span>
            <span class="award-tag-taxes">${escapeHtml(awardDemoTaxes)}</span>
            <span class="award-tag-no-pill">${escapeHtml(awardDynMissingLabel)}</span>
          </div>
        </div>
        <p class="award-tag-caption">${escapeHtml(awardFigureCaption)}</p>
      </div>
    `;
    const balanceNoteHtml = isHe
      ? 'כדי שהתג <span class="award-help-tag-inline">בונוס זמין</span> (<span class="award-help-tag-inline" dir="ltr">Award available</span>) יופיע באתר אל על, נדרשת בחשבון יתרת נקודות שמספיקה לפחות לכיוון אחד לנוסע. נקודות שנמצאות בכרטיס האשראי ועוד לא הומרו למתמיד אינן נספרות — המירו אותן קודם.'
      : 'For the <span class="award-help-tag-inline" dir="ltr">Award available</span> tag to appear on EL AL\'s site, your Matmid account must hold enough points for at least one direction per traveller. Credit-card points that haven\'t been converted yet don\'t count — convert them first.';
    const step2BalanceNoteHtml = `<div class="handoff-balance-note"><span aria-hidden="true">⚠️</span> <span>${balanceNoteHtml}</span></div>`;

    const step3Title = isHe ? 'בדקו כמות מושבי בונוס מדויקת והזמינו' : 'Check exact bonus seat count & book';
    const step3Body = isHe
      ? 'אמתו את זמינות מושבי הבונוס העדכנית (שעלולה להיות נמוכה יותר ממחשבון אל על, במיוחד בטיסות סאן דור) והשלימו את ההזמנה ישירות באתר אל על.'
      : 'Confirm live bonus seat availability (which may be lower than EL AL\'s calculator, especially on Sun d\'Or flights) and complete your booking directly on EL AL.';

    const slipDatesHtml = ow.isOneWay
      ? `<span class="handoff-slip-dates" dir="ltr">${escapeHtml(ow.flightDateIso)}</span>`
      : `<span class="handoff-slip-dates" dir="ltr">${escapeHtml(depIso)} → ${escapeHtml(retIso)}</span>`;

    const awardPricing =
      it && it.elal_award_pricing && typeof it.elal_award_pricing === 'object'
        ? it.elal_award_pricing
        : null;
    let handoffAwardPricingHtml = '';
    if (awardPricing && Number(awardPricing.active_points) > 0) {
      const apIsOneWay = isOneWayAwardItinerary(it, awardPricing);
      const rawApActive = Math.round(Number(awardPricing.active_points));
      const apRegular = Math.round(Number(awardPricing.regular_points || rawApActive));
      const apFlycard = Math.round(Number(awardPricing.flycard_points || rawApActive));
      const rawApTier = String(awardPricing.active_rate_tier || 'MATMID').trim().toUpperCase();
      const apTier =
        apIsOneWay && rawApTier === 'FLYCARD_TUESDAY_50' ? 'FLYCARD' : rawApTier;
      const apIsFc = apTier === 'FLYCARD' || apTier === 'FLYCARD_TUESDAY_50';
      const apTue = apIsOneWay ? false : Boolean(awardPricing.tuesday_deal_applied);
      const apTuePts =
        !apIsOneWay && awardPricing.tuesday_flycard_points > 0
          ? Math.round(Number(awardPricing.tuesday_flycard_points))
          : null;
      const apActive = apIsOneWay
        ? (apIsFc ? apFlycard : apRegular)
        : rawApActive;
      const apSeasonLbl = (code) => {
        const s = String(code || '').toUpperCase();
        if (s === 'WINTER') return isHe ? 'חורף' : 'Winter';
        if (s === 'SUMMER') return isHe ? 'קיץ' : 'Summer';
        return isHe ? 'חורף+קיץ' : 'Winter+Summer';
      };
      const apLegs = [];
      if (awardPricing.outbound_leg && Number(awardPricing.outbound_leg.regular_points) > 0) {
        const ol = awardPricing.outbound_leg;
        const olPts = apIsFc
          ? (!apIsOneWay && ol.tuesday_deal_applied && ol.tuesday_flycard_points > 0
              ? ol.tuesday_flycard_points
              : ol.flycard_points)
          : ol.regular_points;
        apLegs.push(
          isHe
            ? `הלוך (${ol.iata} · ${apSeasonLbl(ol.season)}): ${Math.round(Number(olPts)).toLocaleString('en-US')} נק׳`
            : `Outbound (${ol.iata} · ${apSeasonLbl(ol.season)}): ${Math.round(Number(olPts)).toLocaleString('en-US')} pts`
        );
      }
      if (awardPricing.inbound_leg && Number(awardPricing.inbound_leg.regular_points) > 0) {
        const il = awardPricing.inbound_leg;
        const ilPts = apIsFc
          ? (!apIsOneWay && il.tuesday_deal_applied && il.tuesday_flycard_points > 0
              ? il.tuesday_flycard_points
              : il.flycard_points)
          : il.regular_points;
        apLegs.push(
          isHe
            ? `חזור (${il.iata} · ${apSeasonLbl(il.season)}): ${Math.round(Number(ilPts)).toLocaleString('en-US')} נק׳`
            : `Return (${il.iata} · ${apSeasonLbl(il.season)}): ${Math.round(Number(ilPts)).toLocaleString('en-US')} pts`
        );
      }
      const apTierBadge =
        apTier === 'FLYCARD_TUESDAY_50'
          ? (isHe ? 'FLY CARD + -50% שלישי' : 'FLY CARD + -50% Tue')
          : apIsFc
            ? 'FLY CARD'
            : (isHe ? 'מתמיד רגיל' : 'Regular Matmid');
      const isAuthedHandoff = Boolean(state.auth && state.auth.authenticated);
      let apCompareNoteHtml = '';
      if (!apIsFc) {
        const cmpPts = apTue && apTuePts > 0 ? apTuePts : apFlycard;
        if (cmpPts > 0) {
          const cmpTxt = isHe
            ? `למחזיקי FLY CARD: ${cmpPts.toLocaleString('en-US')} נק׳`
            : `FLY CARD holders: ${cmpPts.toLocaleString('en-US')} pts`;
          if (isAuthedHandoff) {
            const switchLbl = isHe ? 'הפעל בפרופיל' : 'Enable in profile';
            apCompareNoteHtml = `<div class="handoff-award-pricing-note"><span>${escapeHtml(cmpTxt)}</span><button type="button" class="handoff-flycard-switch-btn" data-open-profile-flycard="true">${escapeHtml(switchLbl)}</button></div>`;
          } else {
            apCompareNoteHtml = `<div class="handoff-award-pricing-note">${escapeHtml(cmpTxt)}</div>`;
          }
        }
      }
      const apBasisLbl =
        String(awardPricing.basis || 'ROUND_TRIP').toUpperCase() === 'ONE_WAY'
          ? (isHe ? 'כרטיס בודד · כיוון אחד' : 'Single ticket · one-way')
          : (isHe ? 'כרטיס בודד · הלוך־חזור' : 'Single ticket · round-trip');
      handoffAwardPricingHtml = `
        <div class="handoff-award-pricing-strip" data-points-tier="${escapeHtml(apTier)}">
          <div class="handoff-award-pricing-top">
            <span class="handoff-award-pricing-label">🪙 ${escapeHtml(apBasisLbl)}</span>
            <span class="handoff-award-pricing-tier">${escapeHtml(apTierBadge)}</span>
          </div>
          <div class="handoff-award-pricing-val-row">
            <strong class="handoff-award-pricing-pts" dir="ltr">${apActive.toLocaleString('en-US')}</strong>
            <span class="handoff-award-pricing-unit">${isHe ? 'נק׳ + מיסי נמל · לפי תעריף אל על הרשמי' : 'pts + taxes · official EL AL chart'}</span>
          </div>
          ${apLegs.length > 0 ? `<div class="handoff-award-pricing-legs">${escapeHtml(apLegs.join(' + '))}</div>` : ''}
          ${apCompareNoteHtml}
        </div>
      `;
    }

    bodyEl.innerHTML = `
      <div class="handoff-cheatsheet" id="booking-handoff-cheatsheet" data-bonus-directions="${escapeHtml(dirInfo.dirAttr)}">
        <div class="handoff-slip-head">
          <div class="handoff-slip-top">
            <div class="handoff-slip-dest">
              <span class="handoff-slip-icon" aria-hidden="true">${destIcon}</span>
              <strong class="handoff-slip-city">${escapeHtml(cityTitle)}</strong>
              ${openJawBadgeHtml}
            </div>
            <span class="handoff-slip-route" dir="ltr">${escapeHtml(routeDisplay)}</span>
          </div>
          <div class="handoff-slip-meta">
            ${slipDatesHtml}
            <span class="handoff-slip-sep" aria-hidden="true">·</span>
            <span class="handoff-slip-nights">${escapeHtml(nightsText)}</span>
            <span class="handoff-slip-sep" aria-hidden="true">·</span>
            <span class="handoff-slip-cabin">${escapeHtml(cabinText)}</span>
            <span class="handoff-slip-sep" aria-hidden="true">·</span>
            <span class="handoff-slip-pax">${escapeHtml(paxInfo.paxSummaryText)}</span>
          </div>
        </div>
        <div class="handoff-slip-coverage">
          <span class="${coveragePillCls}">
            <span class="bonus-direction-dot" aria-hidden="true"></span>
            <span>${escapeHtml(directionStatement)}</span>
          </span>
        </div>
        ${handoffLegsHtml}
        ${handoffAwardPricingHtml}
      </div>

      <ol class="handoff-steps" id="booking-handoff-steps">
        <li class="handoff-step">
          <span class="handoff-step-num" dir="ltr" aria-hidden="true">1</span>
          <div class="handoff-step-content">
            <strong class="handoff-step-title">${escapeHtml(step1Title)}</strong>
            <p class="handoff-step-desc">${escapeHtml(step1Body)}</p>
            ${step1TuesdayPartialHtml}
          </div>
        </li>
        <li class="handoff-step">
          <span class="handoff-step-num" dir="ltr" aria-hidden="true">2</span>
          <div class="handoff-step-content">
            <strong class="handoff-step-title">${escapeHtml(step2Title)}</strong>
            <p class="handoff-step-desc">${escapeHtml(step2Body)}</p>
            ${awardTagFigureHtml}
            ${step2BalanceNoteHtml}
          </div>
        </li>
        <li class="handoff-step">
          <span class="handoff-step-num" dir="ltr" aria-hidden="true">3</span>
          <div class="handoff-step-content">
            <strong class="handoff-step-title">${escapeHtml(step3Title)}</strong>
            <p class="handoff-step-desc">${escapeHtml(step3Body)}</p>
            ${step3CalloutHtml}
          </div>
        </li>
      </ol>
    `;

    const dirTagHe =
      handoffDir === 'outbound'
        ? `הלוך (\u2066${orig} → ${dest}\u2069)`
        : handoffDir === 'inbound'
          ? `חזור (\u2066${retOrig} → ${orig}\u2069)`
          : '';
    const dirTagEn =
      handoffDir === 'outbound'
        ? `Outbound (${orig} → ${dest})`
        : handoffDir === 'inbound'
          ? `Return (${retOrig} → ${orig})`
          : '';
    const fullPartyUrl =
      resolveElAlDirectionalBookingUrl(it, handoffDir, false) || 'https://www.google.com/travel/flights';
    const singleAdultUrl =
      resolveElAlDirectionalBookingUrl(it, handoffDir, true) || fullPartyUrl;
    const travelersCountLabel = isHe
      ? (totalTravelers === 1 ? 'נוסע 1' : `${totalTravelers} נוסעים`)
      : (totalTravelers === 1 ? '1 traveler' : `${totalTravelers} travelers`);

    let ctaHtml = '';
    if (tuesdayCtx.useTuesdayDirect) {
      const tueLabel = isHe
        ? (dirTagHe
            ? `🏷️ המשך לעמוד מבצע יום שלישי · ${dirTagHe}`
            : `🏷️ המשך לעמוד מבצע יום שלישי (${tuesdayCtx.discountPct}% הנחה)`)
        : (dirTagEn
            ? `🏷️ Continue to Tuesday Deal · ${dirTagEn}`
            : `🏷️ Continue to EL AL Tuesday ${tuesdayCtx.discountPct}% Deal`);
      ctaHtml = `
        <a class="btn-handoff-primary" id="btn-handoff-book-full" href="${escapeHtml(tuesdayCtx.dealUrl)}" target="_blank" rel="noopener noreferrer" data-handoff-cta="tuesday-deal-direct" data-handoff-priority="primary">
          <span>${escapeHtml(tueLabel)}</span>
          <span dir="ltr" aria-hidden="true">↗</span>
        </a>
      `;
    } else if (seatedCount <= 1) {
      const label = isHe
        ? (dirTagHe ? `✈️ המשך להזמנת ${dirTagHe}` : '✈️ המשך להזמנת כרטיס בונוס')
        : (dirTagEn ? `✈️ Continue to ${dirTagEn}` : '✈️ Continue to Bonus Booking');
      ctaHtml = `
        <a class="btn-handoff-primary" id="btn-handoff-book-full" href="${escapeHtml(fullPartyUrl)}" target="_blank" rel="noopener noreferrer" data-handoff-cta="full-party" data-handoff-priority="primary">
          <span>${escapeHtml(label)}</span>
          <span dir="ltr" aria-hidden="true">↗</span>
        </a>
      `;
    } else if (warnNeeded) {
      const singleLabel = isHe
        ? (dirTagHe ? `✈️ המשך להזמנת ${dirTagHe} עבור נוסע 1 (מומלץ)` : '✈️ המשך להזמנה עבור נוסע 1 (מומלץ)')
        : (dirTagEn ? `✈️ Continue to ${dirTagEn} for 1 Adult (Recommended)` : '✈️ Continue Booking for 1 Adult (Recommended)');
      const fullLabel = isHe
        ? (dirTagHe ? `המשך להזמנת ${dirTagHe} לכל ההרכב (${travelersCountLabel})` : `המשך להזמנה לכל ההרכב (${travelersCountLabel})`)
        : (dirTagEn ? `Continue to ${dirTagEn} for Full Party (${travelersCountLabel})` : `Continue Booking for Full Party (${travelersCountLabel})`);
      ctaHtml = `
        <a class="btn-handoff-primary" id="btn-handoff-book-single" href="${escapeHtml(singleAdultUrl)}" target="_blank" rel="noopener noreferrer" data-handoff-cta="single-adult" data-handoff-priority="primary">
          <span>${escapeHtml(singleLabel)}</span>
          <span dir="ltr" aria-hidden="true">↗</span>
        </a>
        <a class="btn-handoff-secondary" id="btn-handoff-book-full" href="${escapeHtml(fullPartyUrl)}" target="_blank" rel="noopener noreferrer" data-handoff-cta="full-party" data-handoff-priority="secondary">
          <span>${escapeHtml(fullLabel)}</span>
          <span dir="ltr" aria-hidden="true">↗</span>
        </a>
      `;
    } else {
      const fullLabel = isHe
        ? (dirTagHe ? `✈️ המשך להזמנת ${dirTagHe} (${travelersCountLabel})` : `✈️ המשך להזמנת כרטיס בונוס (${travelersCountLabel})`)
        : (dirTagEn ? `✈️ Continue to ${dirTagEn} (${travelersCountLabel})` : `✈️ Continue to Bonus Booking (${travelersCountLabel})`);
      const singleLabel = isHe
        ? (dirTagHe ? `בדיקת ${dirTagHe} עבור נוסע 1 בלבד` : 'בדיקה עבור נוסע 1')
        : (dirTagEn ? `Check ${dirTagEn} for 1 Adult Only` : 'Check for 1 Adult Only');
      ctaHtml = `
        <a class="btn-handoff-primary" id="btn-handoff-book-full" href="${escapeHtml(fullPartyUrl)}" target="_blank" rel="noopener noreferrer" data-handoff-cta="full-party" data-handoff-priority="primary">
          <span>${escapeHtml(fullLabel)}</span>
          <span dir="ltr" aria-hidden="true">↗</span>
        </a>
        <a class="btn-handoff-secondary" id="btn-handoff-book-single" href="${escapeHtml(singleAdultUrl)}" target="_blank" rel="noopener noreferrer" data-handoff-cta="single-adult" data-handoff-priority="secondary">
          <span>${escapeHtml(singleLabel)}</span>
          <span dir="ltr" aria-hidden="true">↗</span>
        </a>
      `;
    }
    ctaGroupEl.innerHTML = ctaHtml;
  }

  function openBookingHandoffModal(proposal, opts) {
    if (!proposal) return;
    const options = opts || {};
    if (state.isSharePlanOpen) {
      closeSharePlanModal({ restoreFocus: false });
    }
    if (state.isTuesdayDealOpen) {
      closeTuesdayDealModal({ restoreFocus: false });
    }
    if (state.isCalendarVisible) {
      setCalendarVisibility(false, { restoreFocus: false });
    }
    if (state.isProfileSheetOpen) {
      setProfileSheetOpen(false, { restoreFocus: false });
    }
    if (state.isAuthPopoverOpen) {
      setAuthPopoverOpen(false, { restoreFocus: false });
    }
    setDesktopMenuOpen(false);
    if (state.isMobileMoreOpen) {
      setMobileMoreOpen(false);
    }
    if (state.isSearchFiltersOpen) {
      setSearchFiltersOpen(false);
    }
    if (state.isDestPickerOpen) {
      setDestPickerOpen(false);
    }
    if (window.FVP_M6 && typeof window.FVP_M6.closeOverlay === 'function') {
      window.FVP_M6.closeOverlay();
    }
    clearOpenKpiTooltips();
    closeAllCardMoreMenus(null);

    const wasOpen = Boolean(state.isBookingHandoffOpen);
    const pageScrollbarPx =
      typeof window !== 'undefined' && window.innerWidth >= 768
        ? (document.body.classList.contains('is-sheet-locked')
            ? bookingHandoffScrollbarPx
            : Math.max(0, window.innerWidth - document.documentElement.clientWidth))
        : 0;

    state.isBookingHandoffOpen = true;
    state.bookingHandoffProposal = proposal;
    state.bookingHandoffDirection =
      options.direction === 'outbound' || options.direction === 'inbound'
        ? options.direction
        : null;
    if (!wasOpen) {
      const activeEl = document.activeElement;
      bookingHandoffOpenerEl =
        options.opener || (activeEl && activeEl !== document.body ? activeEl : null);
    }

    renderBookingHandoffModalContent();

    const suppressInput = document.getElementById('input-booking-handoff-suppress');
    if (suppressInput) {
      suppressInput.checked = isBookingHandoffSuppressed();
    }

    const backdrop = document.getElementById('booking-handoff-backdrop');
    const modal = document.getElementById('booking-handoff-modal');
    if (backdrop) {
      backdrop.removeAttribute('hidden');
      backdrop.style.display = 'block';
    }
    if (modal) {
      modal.removeAttribute('hidden');
      modal.style.display = 'flex';
      modal.classList.add('is-open');
      modal.setAttribute('role', 'dialog');
      modal.setAttribute('aria-modal', 'true');
    }

    BOOKING_HANDOFF_INERT_SELECTORS.forEach((sel) => {
      const el = document.querySelector(sel);
      if (el) el.setAttribute('inert', '');
    });

    syncBodyScrollLock();
    bookingHandoffScrollbarPx = pageScrollbarPx;
    if (bookingHandoffScrollbarPx > 0) {
      const scrollbarSide =
        getComputedStyle(document.documentElement).direction === 'rtl'
          ? 'padding-inline-start'
          : 'padding-inline-end';
      document.body.style.setProperty(scrollbarSide, `${bookingHandoffScrollbarPx}px`);
    }

    const closeBtn = document.getElementById('btn-close-booking-handoff');
    if (closeBtn && options.focusContent !== false) {
      setTimeout(() => {
        if (!state.isBookingHandoffOpen) return;
        closeBtn.focus();
      }, 40);
    }
  }

  function closeBookingHandoffModal(opts) {
    const options = opts || {};
    const wasOpen = Boolean(state.isBookingHandoffOpen);
    state.isBookingHandoffOpen = false;
    state.bookingHandoffProposal = null;
    state.bookingHandoffDirection = null;

    const backdrop = document.getElementById('booking-handoff-backdrop');
    const modal = document.getElementById('booking-handoff-modal');
    if (modal) {
      modal.setAttribute('hidden', '');
      modal.style.display = 'none';
      modal.classList.remove('is-open');
      modal.removeAttribute('role');
      modal.removeAttribute('aria-modal');
    }
    if (backdrop) {
      backdrop.setAttribute('hidden', '');
      backdrop.style.display = 'none';
    }

    BOOKING_HANDOFF_INERT_SELECTORS.forEach((sel) => {
      const el = document.querySelector(sel);
      if (!el) return;
      if (state.profileSheetView !== 'travelers' && !state.isCalendarVisible && !state.isSharePlanOpen && !state.isTuesdayDealOpen) {
        el.removeAttribute('inert');
      }
    });

    if (bookingHandoffScrollbarPx > 0 && state.profileSheetView !== 'travelers' && !state.isSharePlanOpen && !state.isTuesdayDealOpen) {
      document.body.style.removeProperty('padding-inline-start');
      document.body.style.removeProperty('padding-inline-end');
    }
    bookingHandoffScrollbarPx = 0;

    syncBodyScrollLock();

    if (wasOpen && options.restoreFocus !== false) {
      const activeEl = document.activeElement;
      const focusWasInside =
        !activeEl || activeEl === document.body || Boolean(modal && modal.contains(activeEl));
      if (focusWasInside && bookingHandoffOpenerEl && document.contains(bookingHandoffOpenerEl)) {
        bookingHandoffOpenerEl.focus();
      }
    }
    bookingHandoffOpenerEl = null;
  }

  function buildSharePlanPayload(proposal) {
    const p = proposal || {};
    const it = p.itinerary || {};
    const isHe = state.locale === 'he';
    const dirInfo = resolveBonusDirectionInfo(it);
    const ow = resolveOneWayState(p, it, dirInfo);
    const originIata = String(it.origin_iata || 'TLV').toUpperCase();
    const destIata = String(it.destination_iata || '').toUpperCase();
    const retOrigIata = String(it.return_origin_iata || destIata).toUpperCase();
    const isDegradedOpenJawInbound = Boolean(
      ow.isInboundOnly && retOrigIata && destIata && retOrigIata !== destIata
    );
    const effectiveOwDestIata = isDegradedOpenJawInbound ? retOrigIata : destIata;
    const destName = isDegradedOpenJawInbound
      ? resolveLocalizedCityShortName(effectiveOwDestIata, '', '', isHe)
      : (isHe
          ? (it.destination_city_he || it.destination_city_en || it.destination_iata || '')
          : (it.destination_city_en || it.destination_city || it.destination_iata || ''));
    const outLeg = Array.isArray(it.outbound_legs) && it.outbound_legs[0] ? it.outbound_legs[0] : {};
    const inLeg = Array.isArray(it.inbound_legs) && it.inbound_legs[0] ? it.inbound_legs[0] : {};
    const fmtLeg = (leg, seats, isTwoPlus) => {
      const fn = String(leg.flight_number || '').trim();
      const depT = String(leg.departure_time_local || '').trim();
      const arrT = String(leg.arrival_time_local || '').trim();
      const times = depT && arrT ? `${depT}–${arrT}` : '';
      const seatsNum = Number(seats || 0);
      if (ow.isOneWay && (!fn || fn === 'LY_CASH' || seatsNum < 1)) {
        return '';
      }
      let seatsTxt = '';
      if (seatsNum >= 1) {
        const sLabel = isTwoPlus && seatsNum >= 2 ? '\u20662+\u2069' : `\u2066${seatsNum}\u2069`;
        seatsTxt = isHe ? `${sLabel} מושבי בונוס` : `${sLabel} bonus seats`;
      } else {
        seatsTxt = isHe ? 'כרטיס מסחרי' : 'Commercial fare';
      }
      const codeAndTimes = [fn && fn !== 'LY_CASH' ? fn : '', times].filter(Boolean).join(' · ');
      const isolatedFlight = codeAndTimes ? `\u2066${codeAndTimes}\u2069` : '';
      return [isolatedFlight, seatsTxt].filter(Boolean).join(' · ');
    };
    const bonusSummary =
      dirInfo.coverage === 'BOTH_DIRECTIONS'
        ? (isHe ? 'בונוס בשני הכיוונים' : 'Bonus seats in both directions')
        : dirInfo.coverage === 'OUTBOUND_ONLY'
          ? (isHe ? 'בונוס בהלוך בלבד' : 'Bonus outbound only')
          : dirInfo.coverage === 'INBOUND_ONLY'
            ? (isHe ? 'בונוס בחזור בלבד' : 'Bonus return only')
            : (isHe ? 'טיסות אל על מסחריות' : 'EL AL commercial flights');

    const activeProf = state.lastSearchProfile || state.profile;
    const isWpCard = isWorkplaceModeProfile(activeProf);
    const adultsCnt = Math.max(1, Number((activeProf && activeProf.adults_count) || 2));
    const kidsCnt = Array.isArray(activeProf && activeProf.children) ? activeProf.children.length : 0;
    const partySummary = isHe
      ? `${adultsCnt} מבוגרים${kidsCnt > 0 ? ` · ${kidsCnt} ילדים` : ' · ללא ילדים'}`
      : `${adultsCnt} Adults${kidsCnt > 0 ? ` · ${kidsCnt} Kids` : ' · No kids'}`;

    let workdaysSummary = '';
    let schoolFitSummary = '';
    if (!ow.isOneWay) {
      const wdCost =
        p.workplace_vacation_days_cost !== undefined && p.workplace_vacation_days_cost !== null
          ? Number(p.workplace_vacation_days_cost)
          : null;
      const wdSaved =
        p.workdays_saved_count !== undefined && p.workdays_saved_count !== null
          ? Number(p.workdays_saved_count)
          : null;
      const wdRatio =
        p.workday_efficiency_ratio !== undefined && p.workday_efficiency_ratio !== null
          ? Number(p.workday_efficiency_ratio)
          : null;
      if (wdCost !== null && !Number.isNaN(wdCost)) {
        const costStr = Number.isInteger(wdCost) ? String(wdCost) : wdCost.toFixed(1).replace(/\.0$/, '');
        const dayUnitHe = wdCost === 1 ? 'יום חופש מהעבודה' : 'ימי חופש מהעבודה';
        const dayUnitEn = wdCost === 1 ? 'workday off' : 'workdays off';
        if (isWpCard && wdRatio !== null && wdSaved !== null) {
          const savedStr = Number.isInteger(wdSaved) ? String(wdSaved) : wdSaved.toFixed(1).replace(/\.0$/, '');
          workdaysSummary = isHe
            ? `${costStr} ${dayUnitHe} (נחסכו ${savedStr} ימים · יחס \u2066×${wdRatio.toFixed(1)}\u2069)`
            : `${costStr} ${dayUnitEn} (${savedStr} saved · ×${wdRatio.toFixed(1)} leverage)`;
        } else {
          workdaysSummary = isHe ? `${costStr} ${dayUnitHe}` : `${costStr} ${dayUnitEn}`;
        }
      }

      if (!isWpCard && p.vacation_window && p.vacation_window.holiday_alignment_score !== undefined) {
        const hasScore = Number(p.vacation_window.holiday_alignment_score || 0).toFixed(1);
        const missed = Number(p.vacation_window.total_school_days_missed_across_children || 0);
        schoolFitSummary = isHe
          ? `${hasScore}/100 (${missed} חיסורים)`
          : `${hasScore}/100 (${missed} missed days)`;
      }
    }

    const wm = p.weather_metrics || null;
    const shareActiveStyles =
      (state.lastSearchQuery && state.lastSearchQuery.preferred_vacation_types) ||
      state.selectedVacationTypes ||
      [];
    const shareClimatePres = resolveClimateBadgePresentation(p, wm, shareActiveStyles, isHe);
    let climateSummary = '';
    if (shareClimatePres.mode !== 'MISSING_DATA' && wm) {
      const highRaw = wm.avg_day_high_c ?? wm.avg_max_temp_c ?? wm.avg_high_c;
      const lowRaw = wm.avg_night_low_c ?? wm.avg_min_temp_c ?? wm.avg_low_c;
      if (highRaw !== undefined && lowRaw !== undefined && highRaw !== null && lowRaw !== null) {
        const hi = Math.round(Number(highRaw));
        const lo = Math.round(Number(lowRaw));
        if (shareClimatePres.mode === 'STYLE_MISMATCH') {
          climateSummary = isHe
            ? `\u2066${hi}°/${lo}°C\u2069 · ${shareClimatePres.label}`
            : `${hi}°/${lo}°C · ${shareClimatePres.label}`;
        } else {
          const wScore = shareClimatePres.score !== null ? Math.round(Number(shareClimatePres.score)) : null;
          climateSummary = isHe
            ? `\u2066${hi}°/${lo}°C\u2069${wScore !== null ? ` · אקלים \u2066${wScore}/100\u2069` : ''}`
            : `${hi}°/${lo}°C${wScore !== null ? ` · Climate ${wScore}/100` : ''}`;
        }
      }
    }

    const mergedRaw = ow.isOneWay
      ? []
      : isWpCard && Array.isArray(p.merged_holidays) && p.merged_holidays.length > 0
        ? p.merged_holidays
        : (isWpCard && it.departure_date && it.return_date
            ? detectMergedWorkplaceHolidaysClient(it.departure_date, it.return_date)
            : []);
    const mergedHolidaysText = mergedRaw
      .map((m) => (isHe ? (m.short_name_he || m.name_he) : (m.short_name_en || m.name_en)))
      .filter(Boolean)
      .join(' + ');

    const bookingUrl = resolveElAlBookingUrl(it) || '';
    const singleAdultBookingUrl = resolveElAlSingleAdultGoogleFlightsUrl(it) || '';
    const appUrl =
      typeof window !== 'undefined' &&
      window.location &&
      /^https?:\/\//i.test(String(window.location.origin || ''))
        ? window.location.origin
        : 'https://bonusflights.co.il';

    const owHolHe = ow.isOneWay ? (resolveOneWaySingleDayHoliday(ow.flightDateIso, p, true) || null) : null;
    const owHolEn = ow.isOneWay ? (resolveOneWaySingleDayHoliday(ow.flightDateIso, p, false) || null) : null;
    const owDateContext = ow.isOneWay ? formatOneWayFlightDateContext(ow.flightDateIso, p, isHe) : '';

    return {
      destination_name: destName,
      origin_iata: originIata,
      destination_iata: effectiveOwDestIata,
      return_origin_iata: retOrigIata,
      is_one_way: ow.isOneWay,
      one_way_direction: ow.oneWayDir,
      bonus_direction_coverage: dirInfo.coverage,
      flight_date: ow.isOneWay ? ow.flightDateIso : '',
      flight_date_holiday_he: owHolHe,
      flight_date_holiday_en: owHolEn,
      flight_date_context: owDateContext,
      departure_date: ow.isOneWay ? (ow.isOutboundOnly ? ow.flightDateIso : '') : String(it.departure_date || ''),
      return_date: ow.isOneWay ? (ow.isInboundOnly ? ow.flightDateIso : '') : String(it.return_date || ''),
      trip_nights: ow.isOneWay ? null : Number(it.trip_nights || 1),
      outbound_flight: ow.isOneWay
        ? (ow.isOutboundOnly ? fmtLeg(outLeg, it.outbound_bonus_seats, it.outbound_bonus_seats_is_two_plus) : '')
        : fmtLeg(outLeg, it.outbound_bonus_seats, it.outbound_bonus_seats_is_two_plus),
      return_flight: ow.isOneWay
        ? (ow.isInboundOnly ? fmtLeg(inLeg, it.inbound_bonus_seats, it.inbound_bonus_seats_is_two_plus) : '')
        : fmtLeg(inLeg, it.inbound_bonus_seats, it.inbound_bonus_seats_is_two_plus),
      outbound_has_bonus: Boolean(dirInfo.outbound && dirInfo.outbound.hasBonus),
      inbound_has_bonus: Boolean(dirInfo.inbound && dirInfo.inbound.hasBonus),
      bonus_summary: bonusSummary,
      min_points_text: '',
      workdays_summary: workdaysSummary,
      school_fit_summary: schoolFitSummary,
      climate_summary: climateSummary,
      merged_holidays_text: mergedHolidaysText,
      party_summary: partySummary,
      booking_url: bookingUrl,
      single_adult_booking_url: singleAdultBookingUrl,
      app_url: appUrl
    };
  }

  function buildWhatsAppCaption(plan, personalNote, isHe) {
    const note = String(personalNote || '').trim();
    const parts = [];
    if (plan && plan.is_one_way) {
      const isInOnly =
        plan.one_way_direction === 'INBOUND' ||
        plan.bonus_direction_coverage === 'INBOUND_ONLY' ||
        (!plan.departure_date && Boolean(plan.return_date));
      const routeStr = isInOnly
        ? `${plan.return_origin_iata || plan.destination_iata} → ${plan.origin_iata}`
        : `${plan.origin_iata} → ${plan.destination_iata}`;
      const dateStr = plan.flight_date || plan.departure_date || plan.return_date || '';
      const dirLbl = isInOnly
        ? (isHe ? 'חזור בלבד' : 'Return only')
        : (isHe ? 'הלוך בלבד' : 'Outbound only');
      if (isHe) {
        parts.push(`✈️ טיסת בונוס בכיוון אחד — ${plan.destination_name} (${routeStr}) · ${dateStr} (${dirLbl})`);
        if (note) parts.push(`💬 ${note}`);
        parts.push('📄 מצורף קובץ ה-PDF המעוצב עם פרטי הטיסה ומדריך ההזמנה מ-BonusFlights.');
      } else {
        parts.push(`✈️ One-Way Bonus Flight — ${plan.destination_name} (${routeStr}) · ${dateStr} (${dirLbl})`);
        if (note) parts.push(`💬 ${note}`);
        parts.push('📄 Attached is the styled PDF brochure with flight details & EL AL booking guide from BonusFlights.');
      }
      return parts.join('\n');
    }
    const nightsLbl = formatNightsLabel(plan.trip_nights, isHe);
    if (isHe) {
      parts.push(`✈️ תוכנית חופשה ב${plan.destination_name} (${plan.origin_iata} ⇄ ${plan.destination_iata}) · ${plan.departure_date}–${plan.return_date} (${nightsLbl})`);
      if (note) parts.push(`💬 ${note}`);
      parts.push('📄 מצורף קובץ ה-PDF המעוצב עם כל פרטי הטיסות ומדריך ההזמנה מ-BonusFlights.');
    } else {
      parts.push(`✈️ Vacation Plan to ${plan.destination_name} (${plan.origin_iata} ⇄ ${plan.destination_iata}) · ${plan.departure_date}–${plan.return_date} (${nightsLbl})`);
      if (note) parts.push(`💬 ${note}`);
      parts.push('📄 Attached is the styled PDF brochure with full flight details & EL AL booking guide from BonusFlights.');
    }
    return parts.join('\n');
  }

  function buildSinglePagePdfBytes(jpegBytes, imgW, imgH, linkRectPx, linkUrl) {
    const enc = new TextEncoder();
    const chunks = [];
    let byteLen = 0;
    const pushU8 = (u8) => {
      chunks.push(u8);
      byteLen += u8.length;
    };
    const pushStr = (s) => pushU8(enc.encode(s));

    const pageW = 595.28;
    const pageH = Math.round((imgH / imgW) * pageW * 100) / 100;
    const hasLink = Boolean(linkRectPx && linkUrl && /^https?:\/\//i.test(linkUrl));

    // PDF header + binary marker
    pushStr('%PDF-1.4\n');
    pushU8(new Uint8Array([0x25, 0xE2, 0xE3, 0xCF, 0xD3, 0x0A]));

    const offsets = [0];

    // 1: Catalog
    offsets.push(byteLen);
    pushStr('1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n');

    // 2: Pages
    offsets.push(byteLen);
    pushStr('2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n');

    // 3: Page
    offsets.push(byteLen);
    const annotsClause = hasLink ? ' /Annots [6 0 R]' : '';
    pushStr(
      `3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 ${pageW.toFixed(2)} ${pageH.toFixed(2)}] ` +
        `/Resources << /XObject << /Im0 4 0 R >> >> /Contents 5 0 R${annotsClause} >>\nendobj\n`
    );

    // 4: Image XObject (/DCTDecode)
    offsets.push(byteLen);
    pushStr(
      `4 0 obj\n<< /Type /XObject /Subtype /Image /Width ${imgW} /Height ${imgH} ` +
        `/ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpegBytes.length} >>\nstream\n`
    );
    pushU8(jpegBytes);
    pushStr('\nendstream\nendobj\n');

    // 5: Content Stream
    const streamStr = `q\n${pageW.toFixed(2)} 0 0 ${pageH.toFixed(2)} 0 0 cm\n/Im0 Do\nQ\n`;
    const streamBytes = enc.encode(streamStr);
    offsets.push(byteLen);
    pushStr(`5 0 obj\n<< /Length ${streamBytes.length} >>\nstream\n`);
    pushU8(streamBytes);
    pushStr('endstream\nendobj\n');

    // 6: Optional clickable URI link annotation over booking CTA button
    if (hasLink) {
      const scale = pageW / imgW;
      const lx1 = (linkRectPx.x * scale).toFixed(2);
      const lx2 = ((linkRectPx.x + linkRectPx.w) * scale).toFixed(2);
      const ly2 = (pageH - linkRectPx.y * scale).toFixed(2);
      const ly1 = (pageH - (linkRectPx.y + linkRectPx.h) * scale).toFixed(2);
      const escapedUri = String(linkUrl)
        .replace(/\\/g, '\\\\')
        .replace(/\(/g, '\\(')
        .replace(/\)/g, '\\)');
      offsets.push(byteLen);
      pushStr(
        `6 0 obj\n<< /Type /Annot /Subtype /Link /Rect [${lx1} ${ly1} ${lx2} ${ly2}] ` +
          `/Border [0 0 0] /A << /S /URI /URI (${escapedUri}) >> >>\nendobj\n`
      );
    }

    const xrefOffset = byteLen;
    const objCount = offsets.length;
    pushStr(`xref\n0 ${objCount}\n`);
    pushStr('0000000000 65535 f \n');
    for (let i = 1; i < objCount; i += 1) {
      pushStr(`${String(offsets[i]).padStart(10, '0')} 00000 n \n`);
    }
    pushStr(`trailer\n<< /Size ${objCount} /Root 1 0 R >>\nstartxref\n${xrefOffset}\n%%EOF\n`);

    const out = new Uint8Array(byteLen);
    let pos = 0;
    for (const c of chunks) {
      out.set(c, pos);
      pos += c.length;
    }
    return out;
  }

  function generateVacationPlanPdfArtifact(plan, personalNote, isHe) {
    const W = 1080;
    const outerPad = 32;
    const cardX = outerPad;
    const cardW = W - outerPad * 2;
    const pad = 34;
    const innerW = cardW - pad * 2;
    const fontFamily = "'Heebo', 'Rubik', 'Assistant', -apple-system, BlinkMacSystemFont, 'Segoe UI', Arial, sans-serif";

    const measureCanvas = document.createElement('canvas');
    measureCanvas.width = W;
    measureCanvas.height = 100;
    const mCtx = measureCanvas.getContext('2d');

    const wrapTextLines = (ctx, text, maxW, fontSpec) => {
      const clean = String(text || '').trim();
      if (!clean) return [];
      ctx.font = fontSpec;
      const paragraphs = clean.split(/\n+/);
      const allLines = [];
      for (const para of paragraphs) {
        const words = para.trim().split(/\s+/).filter(Boolean);
        if (words.length === 0) continue;
        let line = words[0];
        for (let i = 1; i < words.length; i += 1) {
          const candidate = `${line} ${words[i]}`;
          if (ctx.measureText(candidate).width <= maxW) {
            line = candidate;
          } else {
            allLines.push(line);
            line = words[i];
          }
        }
        allLines.push(line);
      }
      return allLines;
    };

    const noteClean = String(personalNote || '').trim();
    const noteFont = `600 20px ${fontFamily}`;
    const noteLines = noteClean ? wrapTextLines(mCtx, noteClean, innerW - 44, noteFont) : [];

    const isOneWayPlan = Boolean(plan && plan.is_one_way);
    const isInOnlyPlan =
      isOneWayPlan &&
      (plan.one_way_direction === 'INBOUND' ||
        plan.bonus_direction_coverage === 'INBOUND_ONLY' ||
        (!plan.departure_date && Boolean(plan.return_date)));
    const singleDateStr = String(plan.flight_date || plan.departure_date || plan.return_date || '');

    const metricCards = [];
    if (isOneWayPlan) {
      if (plan.flight_date_context || singleDateStr) {
        metricCards.push({
          icon: '🗓️',
          label: isHe ? 'מועד הטיסה' : 'Flight Date',
          value: plan.flight_date_context || singleDateStr,
          tone: 'azure'
        });
      }
      metricCards.push({
        icon: '🔀',
        label: isHe ? 'אורך החופשה' : 'Trip Length',
        value: isHe ? 'גמיש — לבחירתך בכיוון השני' : 'Flexible — your choice',
        tone: 'neutral'
      });
    }
    if (plan.party_summary) {
      metricCards.push({ icon: '👥', label: isHe ? 'הרכב נוסעים' : 'Travelers', value: plan.party_summary, tone: 'neutral' });
    }
    if (!isOneWayPlan && plan.workdays_summary) {
      metricCards.push({ icon: '💼', label: isHe ? 'חופשת עבודה' : 'Workdays Off', value: plan.workdays_summary, tone: 'pine' });
    }
    if (!isOneWayPlan && plan.school_fit_summary) {
      metricCards.push({ icon: '🏫', label: isHe ? 'התאמה לחופשת בי"ס' : 'School Fit', value: plan.school_fit_summary, tone: 'azure' });
    }
    if (!isOneWayPlan && plan.merged_holidays_text) {
      metricCards.push({ icon: '🌉', label: isHe ? 'חגים בחלון' : 'Holidays', value: plan.merged_holidays_text, tone: 'brass' });
    }
    if (plan.climate_summary) {
      metricCards.push({ icon: '☀️', label: isHe ? 'אקלים צפוי' : 'Climate', value: plan.climate_summary, tone: 'neutral' });
    }

    const guideSteps = isHe
      ? [
          '1. נכנסים לקישור הטיסה, בוחרים את טיסות אל על המוצגות מעלה וממשיכים משם לאתר אל על (elal.com).',
          '2. באתר אל על יש להתחבר קודם לחשבון המתמיד (Login) — ורק לאחר ההתחברות רואים את זמינות כרטיסי הבונוס.',
          '3. טיפ חשוב במעל 2 נוסעים: אם לא רואים בונוס, בדקו קודם עבור נוסע 1 והעלו בהדרגה (ייתכן שיש רק 1–2 כרטיסים).'
        ]
      : [
          '1. Open the booking link, pick the EL AL flights shown above, and click through to elal.com.',
          '2. Sign in to your Matmid account on elal.com first — award seats only appear after login.',
          '3. Tip for 3+ passengers: check 1 passenger first and scale up to see exact bonus seat inventory.'
        ];
    const guideBodyFont = `500 18px ${fontFamily}`;
    const wrappedGuideSteps = guideSteps.map((s) => wrapTextLines(mCtx, s, innerW - 44, guideBodyFont));
    const guideTotalLines = wrappedGuideSteps.reduce((acc, arr) => acc + arr.length, 0);

    // Compute exact dynamic height so there is zero clipping and zero blank tail
    const headerH = 200;
    const noteBoxH = noteLines.length > 0 ? 44 + noteLines.length * 28 + 18 : 0;
    const bonusRowH = plan.min_points_text ? 92 : 52;
    const flightsBoxH = 140;
    const metricRows = Math.ceil(metricCards.length / 2);
    const metricsSectionH = metricRows > 0 ? metricRows * 96 + (metricRows - 1) * 14 + 22 : 0;
    const tearLineH = 44;
    const guideBoxH = 58 + guideTotalLines * 26 + guideSteps.length * 10 + 18;
    const ctaBoxH = plan.booking_url ? 82 : 0;
    const footerH = 62;
    const cardH =
      headerH +
      24 +
      noteBoxH +
      bonusRowH +
      flightsBoxH +
      22 +
      metricsSectionH +
      tearLineH +
      guideBoxH +
      (ctaBoxH ? 18 + ctaBoxH : 0) +
      20 +
      footerH;
    const H = cardH + outerPad * 2;

    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d');

    const drawRoundedRect = (x, y, w, h, r) => {
      const rad = Math.min(r, w / 2, h / 2);
      ctx.beginPath();
      ctx.moveTo(x + rad, y);
      ctx.lineTo(x + w - rad, y);
      ctx.quadraticCurveTo(x + w, y, x + w, y + rad);
      ctx.lineTo(x + w, y + h - rad);
      ctx.quadraticCurveTo(x + w, y + h, x + w - rad, y + h);
      ctx.lineTo(x + rad, y + h);
      ctx.quadraticCurveTo(x, y + h, x, y + h - rad);
      ctx.lineTo(x, y + rad);
      ctx.quadraticCurveTo(x, y, x + rad, y);
      ctx.closePath();
    };

    const drawTopRoundedRect = (x, y, w, h, r) => {
      ctx.beginPath();
      ctx.moveTo(x + r, y);
      ctx.lineTo(x + w - r, y);
      ctx.quadraticCurveTo(x + w, y, x + w, y + r);
      ctx.lineTo(x + w, y + h);
      ctx.lineTo(x, y + h);
      ctx.lineTo(x, y + r);
      ctx.quadraticCurveTo(x, y, x + r, y);
      ctx.closePath();
    };

    const drawBottomRoundedRect = (x, y, w, h, r) => {
      ctx.beginPath();
      ctx.moveTo(x, y);
      ctx.lineTo(x + w, y);
      ctx.lineTo(x + w, y + h - r);
      ctx.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
      ctx.lineTo(x + r, y + h);
      ctx.quadraticCurveTo(x, y + h, x, y + h - r);
      ctx.closePath();
    };

    // 1. Outer background & main boarding-pass card
    ctx.fillStyle = '#EEF3F8';
    ctx.fillRect(0, 0, W, H);

    ctx.save();
    ctx.shadowColor = 'rgba(11, 31, 58, 0.14)';
    ctx.shadowBlur = 24;
    ctx.shadowOffsetY = 10;
    drawRoundedRect(cardX, outerPad, cardW, cardH, 26);
    ctx.fillStyle = '#FFFFFF';
    ctx.fill();
    ctx.restore();

    drawRoundedRect(cardX, outerPad, cardW, cardH, 26);
    ctx.strokeStyle = '#CBD5E1';
    ctx.lineWidth = 2;
    ctx.stroke();

    const startX = isHe ? cardX + cardW - pad : cardX + pad;
    const endX = isHe ? cardX + pad : cardX + cardW - pad;
    const setAlignedText = (alignStart) => {
      ctx.direction = isHe ? 'rtl' : 'ltr';
      if (alignStart) {
        ctx.textAlign = isHe ? 'right' : 'left';
      } else {
        ctx.textAlign = isHe ? 'left' : 'right';
      }
    };

    // 2. Flight-Deck Navy Header
    let y = outerPad;
    const hdrGrad = ctx.createLinearGradient(cardX, y, cardX + cardW, y + headerH);
    hdrGrad.addColorStop(0, '#0B1F3A');
    hdrGrad.addColorStop(1, '#14386B');
    drawTopRoundedRect(cardX, y, cardW, headerH, 26);
    ctx.fillStyle = hdrGrad;
    ctx.fill();

    // Subtle brass accent line under header
    ctx.fillStyle = '#F59E0B';
    ctx.fillRect(cardX, y + headerH - 5, cardW, 5);

    ctx.textBaseline = 'top';
    setAlignedText(true);
    ctx.fillStyle = '#FCD34D';
    ctx.font = `800 24px ${fontFamily}`;
    ctx.fillText('BonusFlights', startX, y + 26);

    setAlignedText(false);
    ctx.fillStyle = '#CBD5E1';
    ctx.font = `600 17px ${fontFamily}`;
    ctx.fillText(
      isHe ? 'תוכנית חופשה וכרטיסי בונוס באל על' : 'EL AL Award Vacation Plan',
      endX,
      y + 30
    );

    setAlignedText(true);
    ctx.fillStyle = '#FFFFFF';
    ctx.font = `800 40px ${fontFamily}`;
    const retOrigPdf = plan.return_origin_iata || plan.destination_iata;
    const routePairPdf = isOneWayPlan
      ? (isInOnlyPlan ? `${retOrigPdf} → ${plan.origin_iata}` : `${plan.origin_iata} → ${plan.destination_iata}`)
      : `${plan.origin_iata} ⇄ ${plan.destination_iata}`;
    const routeHeadline = `${plan.destination_name}  ·  ${routePairPdf}`;
    ctx.fillText(routeHeadline, startX, y + 70);

    // Date & nights pill inside header
    const oneWayDirPillPdf = isInOnlyPlan
      ? (isHe ? 'כיוון אחד · חזור' : 'One-way · Return')
      : (isHe ? 'כיוון אחד · הלוך' : 'One-way · Outbound');
    const nightsLbl = isOneWayPlan ? oneWayDirPillPdf : formatNightsLabel(plan.trip_nights, isHe);
    const datePillText = isOneWayPlan
      ? `📅  ${singleDateStr}  ·  ${oneWayDirPillPdf}`
      : `📅  ${plan.departure_date} → ${plan.return_date}  ·  ${nightsLbl}`;
    ctx.font = `700 20px ${fontFamily}`;
    const dpW = Math.min(innerW, ctx.measureText(datePillText).width + 38);
    const dpX = isHe ? startX - dpW : startX;
    const dpY = y + 132;
    drawRoundedRect(dpX, dpY, dpW, 42, 21);
    ctx.fillStyle = 'rgba(255, 255, 255, 0.14)';
    ctx.fill();
    ctx.strokeStyle = 'rgba(252, 211, 77, 0.55)';
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.fillStyle = '#FFFFFF';
    ctx.fillText(datePillText, isHe ? dpX + dpW - 19 : dpX + 19, dpY + 10);

    y += headerH + 24;

    // 3. Optional Personal Note Callout
    if (noteLines.length > 0) {
      const nH = 38 + noteLines.length * 28;
      drawRoundedRect(cardX + pad, y, innerW, nH, 14);
      ctx.fillStyle = '#FFFBEB';
      ctx.fill();
      ctx.strokeStyle = '#FDE68A';
      ctx.lineWidth = 1.5;
      ctx.stroke();

      // Accent bar on inline-start edge
      const barX = isHe ? cardX + pad + innerW - 6 : cardX + pad;
      ctx.fillStyle = '#D97706';
      ctx.fillRect(barX, y + 8, 6, nH - 16);

      setAlignedText(true);
      ctx.fillStyle = '#92400E';
      ctx.font = `800 17px ${fontFamily}`;
      ctx.fillText(isHe ? '💬 הערה אישית:' : '💬 Personal note:', isHe ? startX - 18 : startX + 18, y + 12);
      ctx.fillStyle = '#78350F';
      ctx.font = noteFont;
      noteLines.forEach((ln, idx) => {
        ctx.fillText(ln, isHe ? startX - 18 : startX + 18, y + 36 + idx * 28);
      });
      y += nH + 18;
    }

    // 4. Bonus status + Matmid points badges
    setAlignedText(true);
    ctx.font = `800 19px ${fontFamily}`;
    const bonusBadgeTxt = `●  ${plan.bonus_summary || (isHe ? 'טיסות אל על' : 'EL AL Flights')}`;
    const bbW = Math.min(innerW, ctx.measureText(bonusBadgeTxt).width + 34);
    const bbX = isHe ? startX - bbW : startX;
    drawRoundedRect(bbX, y, bbW, 38, 19);
    ctx.fillStyle = '#ECFDF5';
    ctx.fill();
    ctx.strokeStyle = '#86EFAC';
    ctx.lineWidth = 1.5;
    ctx.stroke();
    ctx.fillStyle = '#065F46';
    ctx.fillText(bonusBadgeTxt, isHe ? bbX + bbW - 17 : bbX + 17, y + 9);

    if (plan.min_points_text) {
      y += 46;
      ctx.font = `700 18px ${fontFamily}`;
      const ptsTxt = `🎫  ${plan.min_points_text}`;
      const ptW = Math.min(innerW, ctx.measureText(ptsTxt).width + 32);
      const ptX = isHe ? startX - ptW : startX;
      drawRoundedRect(ptX, y, ptW, 36, 12);
      ctx.fillStyle = '#FFFBEB';
      ctx.fill();
      ctx.strokeStyle = '#FCD34D';
      ctx.lineWidth = 1.5;
      ctx.stroke();
      ctx.fillStyle = '#92400E';
      ctx.fillText(ptsTxt, isHe ? ptX + ptW - 16 : ptX + 16, y + 8);
      y += 46;
    } else {
      y += 52;
    }

    // 5. Outbound & Return Flight Coupons (single full-width coupon for one-way)
    if (isOneWayPlan) {
      const cX = cardX + pad;
      drawRoundedRect(cX, y, innerW, flightsBoxH, 16);
      ctx.fillStyle = '#F0FDF4';
      ctx.fill();
      ctx.strokeStyle = '#86EFAC';
      ctx.lineWidth = 2;
      ctx.stroke();

      const cStartX = isHe ? cX + innerW - 22 : cX + 22;
      setAlignedText(true);
      ctx.fillStyle = '#0D7A5F';
      ctx.font = `800 19px ${fontFamily}`;
      const owTitle = isInOnlyPlan
        ? (isHe ? `🛬 טיסת חזור (בונוס) · ${singleDateStr}` : `🛬 Return Bonus Flight · ${singleDateStr}`)
        : (isHe ? `🛫 טיסת הלוך (בונוס) · ${singleDateStr}` : `🛫 Outbound Bonus Flight · ${singleDateStr}`);
      ctx.fillText(owTitle, cStartX, y + 18);

      const owDetail = isInOnlyPlan ? plan.return_flight : plan.outbound_flight;
      const detailLines = wrapTextLines(
        ctx,
        owDetail || (isHe ? 'פרטי טיסה זמינים בקישור ההזמנה' : 'Flight details via booking link'),
        innerW - 44,
        `700 20px ${fontFamily}`
      );
      ctx.fillStyle = '#0B1F3A';
      ctx.font = `700 20px ${fontFamily}`;
      detailLines.slice(0, 2).forEach((ln, idx) => {
        ctx.fillText(ln, cStartX, y + 52 + idx * 28);
      });

      const owOtherNote = isInOnlyPlan
        ? (isHe ? 'אין טיסת בונוס בהלוך — להזמנה נפרדת בתאריך לבחירתך' : 'No outbound bonus flight — book separately on your dates')
        : (isHe ? 'אין טיסת בונוס בחזור — להזמנה נפרדת בתאריך לבחירתך' : 'No return bonus flight — book separately on your dates');
      ctx.fillStyle = '#475569';
      ctx.font = `600 16px ${fontFamily}`;
      ctx.fillText(owOtherNote, cStartX, y + flightsBoxH - 28);
      y += flightsBoxH + 22;
    } else {
      const colGap = 18;
      const colW = (innerW - colGap) / 2;
      const drawFlightCoupon = (xPos, titleStr, detailStr, hasBonus) => {
        drawRoundedRect(xPos, y, colW, flightsBoxH, 16);
        ctx.fillStyle = hasBonus ? '#F0FDF4' : '#F8FAFC';
        ctx.fill();
        ctx.strokeStyle = hasBonus ? '#86EFAC' : '#CBD5E1';
        ctx.lineWidth = 2;
        ctx.stroke();

        const cStartX = isHe ? xPos + colW - 20 : xPos + 20;
        setAlignedText(true);
        ctx.fillStyle = hasBonus ? '#0D7A5F' : '#475569';
        ctx.font = `800 19px ${fontFamily}`;
        ctx.fillText(titleStr, cStartX, y + 18);

        const detailLines = wrapTextLines(
          ctx,
          detailStr || (isHe ? 'פרטי טיסה זמינים בקישור ההזמנה' : 'Flight details via booking link'),
          colW - 40,
          `700 20px ${fontFamily}`
        );
        ctx.fillStyle = '#0B1F3A';
        ctx.font = `700 20px ${fontFamily}`;
        detailLines.slice(0, 3).forEach((ln, idx) => {
          ctx.fillText(ln, cStartX, y + 54 + idx * 28);
        });
      };

      const outColX = isHe ? cardX + pad + colW + colGap : cardX + pad;
      const inColX = isHe ? cardX + pad : cardX + pad + colW + colGap;
      drawFlightCoupon(
        outColX,
        isHe ? `🛫 טיסת הלוך · ${plan.departure_date}` : `🛫 Outbound · ${plan.departure_date}`,
        plan.outbound_flight,
        plan.outbound_has_bonus
      );
      drawFlightCoupon(
        inColX,
        isHe ? `🛬 טיסת חזור · ${plan.return_date}` : `🛬 Return · ${plan.return_date}`,
        plan.return_flight,
        plan.inbound_has_bonus
      );
      y += flightsBoxH + 22;
    }

    // 6. Trip Metrics 2-Column Grid
    if (metricCards.length > 0) {
      const mGap = 14;
      const mW = (innerW - mGap) / 2;
      const mH = 96;
      const toneStyles = {
        pine: { bg: '#ECFDF5', border: '#A7F3D0', label: '#0D7A5F' },
        azure: { bg: '#EFF6FF', border: '#BFDBFE', label: '#0B3B8C' },
        brass: { bg: '#FFFBEB', border: '#FDE68A', label: '#B45309' },
        neutral: { bg: '#F8FAFC', border: '#CBD5E1', label: '#475569' }
      };
      metricCards.forEach((mc, idx) => {
        const rowIdx = Math.floor(idx / 2);
        const isFirstInRow = idx % 2 === 0;
        const isLastAlone = idx === metricCards.length - 1 && isFirstInRow;
        const tileW = isLastAlone ? innerW : mW;
        const tileX = isLastAlone
          ? cardX + pad
          : isHe
            ? (isFirstInRow ? cardX + pad + mW + mGap : cardX + pad)
            : (isFirstInRow ? cardX + pad : cardX + pad + mW + mGap);
        const tileY = y + rowIdx * (mH + mGap);
        const ts = toneStyles[mc.tone] || toneStyles.neutral;

        drawRoundedRect(tileX, tileY, tileW, mH, 14);
        ctx.fillStyle = ts.bg;
        ctx.fill();
        ctx.strokeStyle = ts.border;
        ctx.lineWidth = 1.5;
        ctx.stroke();

        const tx = isHe ? tileX + tileW - 18 : tileX + 18;
        setAlignedText(true);
        ctx.fillStyle = ts.label;
        ctx.font = `700 17px ${fontFamily}`;
        ctx.fillText(`${mc.icon} ${mc.label}`, tx, tileY + 14);

        const valLines = wrapTextLines(ctx, mc.value, tileW - 36, `700 19px ${fontFamily}`);
        ctx.fillStyle = '#0B1F3A';
        ctx.font = `700 19px ${fontFamily}`;
        valLines.slice(0, 2).forEach((ln, li) => {
          ctx.fillText(ln, tx, tileY + 44 + li * 24);
        });
      });
      y += metricsSectionH;
    }

    // 7. Perforated Boarding-Pass Tear Line + Semicircular Notches
    const tearY = y + tearLineH / 2;
    ctx.save();
    ctx.setLineDash([10, 8]);
    ctx.strokeStyle = '#CBD5E1';
    ctx.lineWidth = 2;
    ctx.beginPath();
    ctx.moveTo(cardX + 24, tearY);
    ctx.lineTo(cardX + cardW - 24, tearY);
    ctx.stroke();
    ctx.restore();

    // Side ticket notches
    for (const notchX of [cardX, cardX + cardW]) {
      ctx.beginPath();
      ctx.arc(notchX, tearY, 16, 0, Math.PI * 2);
      ctx.fillStyle = '#EEF3F8';
      ctx.fill();
      ctx.strokeStyle = '#CBD5E1';
      ctx.lineWidth = 2;
      ctx.stroke();
    }
    y += tearLineH;

    // 8. 3-Step EL AL Booking Guide Card
    drawRoundedRect(cardX + pad, y, innerW, guideBoxH, 16);
    ctx.fillStyle = '#EFF6FF';
    ctx.fill();
    ctx.strokeStyle = '#BFDBFE';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    const gBarX = isHe ? cardX + pad + innerW - 6 : cardX + pad;
    ctx.fillStyle = '#0B3B8C';
    ctx.fillRect(gBarX, y + 10, 6, guideBoxH - 20);

    const gTextX = isHe ? startX - 20 : startX + 20;
    setAlignedText(true);
    ctx.fillStyle = '#0B3B8C';
    ctx.font = `800 20px ${fontFamily}`;
    ctx.fillText(
      isHe ? 'ℹ️ מדריך הזמנה באל על — לפני שממשיכים' : 'ℹ️ EL AL Booking Guide — Before You Book',
      gTextX,
      y + 18
    );

    let gy = y + 52;
    ctx.fillStyle = '#1E293B';
    ctx.font = guideBodyFont;
    wrappedGuideSteps.forEach((stepLines) => {
      stepLines.forEach((ln) => {
        ctx.fillText(ln, gTextX, gy);
        gy += 26;
      });
      gy += 10;
    });
    y += guideBoxH;

    // 9. Clickable Navy Booking CTA Button (linked in PDF /Annot)
    let ctaRect = null;
    if (plan.booking_url) {
      y += 18;
      const ctaH = 66;
      ctaRect = { x: cardX + pad, y, w: innerW, h: ctaH };
      const ctaGrad = ctx.createLinearGradient(ctaRect.x, ctaRect.y, ctaRect.x, ctaRect.y + ctaH);
      ctaGrad.addColorStop(0, '#1347A6');
      ctaGrad.addColorStop(1, '#0B3B8C');
      drawRoundedRect(ctaRect.x, ctaRect.y, ctaRect.w, ctaH, 16);
      ctx.fillStyle = ctaGrad;
      ctx.fill();

      ctx.direction = isHe ? 'rtl' : 'ltr';
      ctx.textAlign = 'center';
      ctx.textBaseline = 'middle';
      ctx.fillStyle = '#FFFFFF';
      ctx.font = `800 22px ${fontFamily}`;
      ctx.fillText(
        isHe
          ? '✈️ לחצו כאן לבדיקת זמינות והזמנת טיסת אל על ↗'
          : '✈️ Click here to check availability & book EL AL flight ↗',
        ctaRect.x + ctaRect.w / 2,
        ctaRect.y + ctaH / 2
      );
      y += ctaBoxH;
    }

    // 10. Branded Footer
    y += 20;
    const footerY = outerPad + cardH - footerH;
    drawBottomRoundedRect(cardX, footerY, cardW, footerH, 26);
    ctx.fillStyle = '#F8FAFC';
    ctx.fill();
    ctx.strokeStyle = '#E2E8F0';
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.moveTo(cardX, footerY);
    ctx.lineTo(cardX + cardW, footerY);
    ctx.stroke();

    ctx.direction = isHe ? 'rtl' : 'ltr';
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = '#64748B';
    ctx.font = `600 16px ${fontFamily}`;
    ctx.fillText(
      isHe
        ? 'תוכנן באמצעות bonusflights.co.il  ·  אפליקציית תכנון חופשות עצמאית שאינה שייכת לאל על'
        : 'Planned with bonusflights.co.il  ·  Independent vacation planner not affiliated with EL AL',
      W / 2,
      footerY + footerH / 2
    );

    const dataUrl = canvas.toDataURL('image/jpeg', 0.94);
    const b64 = dataUrl.split(',')[1] || '';
    const binStr = atob(b64);
    const jpegBytes = new Uint8Array(binStr.length);
    for (let i = 0; i < binStr.length; i += 1) {
      jpegBytes[i] = binStr.charCodeAt(i);
    }

    const pdfBytes = buildSinglePagePdfBytes(jpegBytes, W, H, ctaRect, plan.booking_url);
    const safeDest = String(plan.destination_iata || 'TRIP').replace(/[^A-Z0-9_-]/gi, '');
    const safeDep = String(plan.flight_date || plan.departure_date || plan.return_date || 'plan').replace(/[^0-9-]/g, '');
    const filename = `bonusflights_${safeDest}_${safeDep}.pdf`;
    const blob = new Blob([pdfBytes], { type: 'application/pdf' });
    let file = null;
    try {
      file = new File([blob], filename, { type: 'application/pdf' });
    } catch (_fileErr) {
      file = null;
    }
    if (typeof window !== 'undefined') {
      window.__fvpLastSharePdfMeta = {
        filename,
        size: pdfBytes.length,
        header: String.fromCharCode(...pdfBytes.slice(0, 8)),
        width: W,
        height: H
      };
      window.__fvpLastSharePdfBytes = pdfBytes;
    }
    return { file, blob, filename, pdfBytes };
  }

  function triggerPdfDownload(blob, filename) {
    if (!blob || typeof document === 'undefined' || typeof URL === 'undefined') return;
    const objUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = objUrl;
    a.download = filename;
    a.rel = 'noopener';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(() => {
      try {
        URL.revokeObjectURL(objUrl);
      } catch (_ignore) {
        // Ignore revoke errors
      }
    }, 4000);
  }

  async function handleShareWhatsAppPdf() {
    if (!state.sharePlanProposal || state.sharePlanPdfBusy) return;
    const isHe = state.locale === 'he';
    const noteEl = document.getElementById('input-share-email-note');
    const noteVal = noteEl ? String(noteEl.value || '').trim() : state.sharePlanNoteValue;
    state.sharePlanNoteValue = noteVal;
    state.sharePlanPdfBusy = true;
    state.sharePlanPdfNoticeHe = '';
    state.sharePlanPdfNoticeEn = '';
    renderSharePlanModalContent();

    try {
      const plan = buildSharePlanPayload(state.sharePlanProposal);
      const pdfArt = generateVacationPlanPdfArtifact(plan, noteVal, isHe);
      const caption = buildWhatsAppCaption(plan, noteVal, isHe);
      const canNativeFileShare =
        Boolean(pdfArt.file) &&
        typeof navigator !== 'undefined' &&
        typeof navigator.canShare === 'function' &&
        typeof navigator.share === 'function' &&
        navigator.canShare({ files: [pdfArt.file] });

      if (canNativeFileShare) {
        try {
          await navigator.share({
            files: [pdfArt.file],
            title: isHe ? `תוכנית חופשה ב${plan.destination_name}` : `Vacation Plan to ${plan.destination_name}`,
            text: caption
          });
          state.sharePlanPdfNoticeHe = '✓ קובץ ה-PDF שותף בהצלחה!';
          state.sharePlanPdfNoticeEn = '✓ Branded PDF shared successfully!';
          return;
        } catch (shareErr) {
          if (shareErr && shareErr.name === 'AbortError') {
            return;
          }
          // Fall through to download + WhatsApp Web handoff
        }
      }

      // Desktop / fallback: download branded PDF & open WhatsApp with short intro caption
      triggerPdfDownload(pdfArt.blob, pdfArt.filename);
      const waUrl = `https://wa.me/?text=${encodeURIComponent(caption)}`;
      if (typeof window !== 'undefined' && typeof window.open === 'function') {
        window.open(waUrl, '_blank', 'noopener,noreferrer');
      }
      state.sharePlanPdfNoticeHe = `✓ קובץ ה-PDF המעוצב הורד (${pdfArt.filename}) — גררו או צרפו אותו לצ׳אט בוואטסאפ!`;
      state.sharePlanPdfNoticeEn = `✓ Branded PDF downloaded (${pdfArt.filename}) — attach or drag it into your WhatsApp chat!`;
    } finally {
      state.sharePlanPdfBusy = false;
      if (state.isSharePlanOpen) {
        renderSharePlanModalContent();
      }
    }
  }

  function handleDownloadSharePdf() {
    if (!state.sharePlanProposal || state.sharePlanPdfBusy) return;
    const isHe = state.locale === 'he';
    const noteEl = document.getElementById('input-share-email-note');
    const noteVal = noteEl ? String(noteEl.value || '').trim() : state.sharePlanNoteValue;
    state.sharePlanNoteValue = noteVal;
    const plan = buildSharePlanPayload(state.sharePlanProposal);
    const pdfArt = generateVacationPlanPdfArtifact(plan, noteVal, isHe);
    triggerPdfDownload(pdfArt.blob, pdfArt.filename);
    state.sharePlanPdfNoticeHe = `✓ קובץ ה-PDF הורד (${pdfArt.filename})`;
    state.sharePlanPdfNoticeEn = `✓ PDF downloaded (${pdfArt.filename})`;
    renderSharePlanModalContent();
  }

  function renderSharePlanModalContent() {
    const bodyEl = document.getElementById('share-plan-body');
    const eyebrowEl = document.getElementById('share-plan-eyebrow');
    const titleEl = document.getElementById('share-plan-title');
    const closeBtn = document.getElementById('btn-close-share-plan');
    if (!bodyEl || !state.sharePlanProposal) return;

    const isHe = state.locale === 'he';
    const isAuthed = Boolean(state.auth && state.auth.authenticated && state.auth.user);
    const plan = buildSharePlanPayload(state.sharePlanProposal);

    if (eyebrowEl) {
      eyebrowEl.textContent = isHe ? 'שיתוף תוכנית חופשה' : 'Share Vacation Plan';
    }
    if (titleEl) {
      titleEl.textContent = isHe
        ? `שתף את החופשה ב${plan.destination_name}`
        : `Share your ${plan.destination_name} trip`;
    }
    if (closeBtn) {
      closeBtn.setAttribute('aria-label', isHe ? 'סגירת חלון השיתוף' : 'Close share dialog');
    }

    const isOneWayShare = Boolean(plan && plan.is_one_way);
    const isInOnlyShare =
      isOneWayShare &&
      (plan.one_way_direction === 'INBOUND' ||
        plan.bonus_direction_coverage === 'INBOUND_ONLY' ||
        (!plan.departure_date && Boolean(plan.return_date)));
    const singleDateShare = String(plan.flight_date || plan.departure_date || plan.return_date || '');
    const routeShareStr = isOneWayShare
      ? (isInOnlyShare
          ? `${plan.return_origin_iata || plan.destination_iata} → ${plan.origin_iata}`
          : `${plan.origin_iata} → ${plan.destination_iata}`)
      : `${plan.origin_iata} ⇄ ${plan.destination_iata}`;
    const datesPillHtml = isOneWayShare
      ? `<span dir="ltr">${escapeHtml(singleDateShare)}</span> · ${escapeHtml(isInOnlyShare ? (isHe ? 'כיוון אחד · חזור' : 'One-way · Return') : (isHe ? 'כיוון אחד · הלוך' : 'One-way · Outbound'))}`
      : `<span dir="ltr">${escapeHtml(plan.departure_date)} → ${escapeHtml(plan.return_date)}</span> · ${escapeHtml(formatNightsLabel(plan.trip_nights, isHe))}`;

    const summaryChips = [];
    if (plan.bonus_summary) summaryChips.push(`🎫 ${plan.bonus_summary}`);
    if (isOneWayShare) {
      if (plan.flight_date_context) summaryChips.push(`🗓️ ${plan.flight_date_context}`);
      summaryChips.push(`🔀 ${isHe ? 'אורך חופשה גמיש' : 'Flexible trip length'}`);
    }
    if (!isOneWayShare && plan.workdays_summary) summaryChips.push(`💼 ${plan.workdays_summary}`);
    if (!isOneWayShare && plan.school_fit_summary) summaryChips.push(`🏫 ${plan.school_fit_summary}`);
    if (!isOneWayShare && plan.merged_holidays_text) summaryChips.push(`🌉 ${plan.merged_holidays_text}`);
    if (plan.climate_summary) summaryChips.push(`☀️ ${plan.climate_summary}`);

    const summaryHtml = `
      <div class="share-plan-summary-card">
        <div class="share-plan-summary-head">
          <span class="share-plan-dest-title">${escapeHtml(plan.destination_name)} · <span dir="ltr">${escapeHtml(routeShareStr)}</span></span>
          <span class="share-plan-dates-pill">${datesPillHtml}</span>
        </div>
        <div class="share-plan-summary-meta">
          ${summaryChips.map((chip) => `<span class="share-plan-meta-chip">${escapeHtml(chip)}</span>`).join('')}
        </div>
      </div>
    `;

    if (!isAuthed) {
      bodyEl.innerHTML = `
        ${summaryHtml}
        <div class="share-plan-guest-gate" id="share-plan-guest-gate">
          <p class="share-plan-guest-title">
            ${isHe ? '🔒 שיתוף במייל ובוואטסאפ זמין למשתמשים מחוברים עם Google' : '🔒 Email & WhatsApp sharing is available for signed-in Google users'}
          </p>
          <p class="share-plan-guest-copy">
            ${
              isHe
                ? 'התחברו עם חשבון ה-Google שלכם כדי לשלוח את תוכנית החופשה המלאה אוטומטית במייל או לשתף אותה בוואטסאפ בלחיצה אחת. הנתונים שהזנתם יישמרו אוטומטית.'
                : 'Sign in with your Google account to email this complete vacation plan automatically or share it to WhatsApp in one click. Your current inputs will be preserved.'
            }
          </p>
          <button type="button" class="btn-share-google-signin" id="btn-share-google-signin">
            <span aria-hidden="true">G</span>
            <span>${isHe ? 'התחברות עם Google כדי לשתף' : 'Sign in with Google to share'}</span>
          </button>
        </div>
      `;
      return;
    }

    const userEmail = String(state.auth.user.email || '');
    const recipientVal = state.sharePlanRecipientValue || userEmail;
    const noteVal = state.sharePlanNoteValue || '';
    const pdfNoticeText = isHe ? state.sharePlanPdfNoticeHe : state.sharePlanPdfNoticeEn;
    const pdfNoticeHtml = pdfNoticeText
      ? `<div class="share-pdf-notice" id="share-pdf-notice" role="status">${escapeHtml(pdfNoticeText)}</div>`
      : '';
    const statusText = isHe ? state.sharePlanStatusHe : state.sharePlanStatusEn;
    let statusHtml = '';
    if (statusText) {
      const statusCls = state.sharePlanStatusType === 'success' ? 'is-success' : 'is-error';
      const fallbackHtml = state.sharePlanFallbackGmailUrl
        ? `<a class="share-gmail-fallback-link" id="link-share-gmail-fallback" href="${escapeHtml(state.sharePlanFallbackGmailUrl)}" target="_blank" rel="noopener noreferrer">✉️ ${isHe ? 'פתיחה ישירה ב-Gmail Compose' : 'Open directly in Gmail Compose'} ↗</a>`
        : '';
      statusHtml = `
        <div class="share-email-status ${statusCls}" id="share-email-status" role="${state.sharePlanStatusType === 'success' ? 'status' : 'alert'}">
          <span>${escapeHtml(statusText)}</span>
          ${fallbackHtml}
        </div>
      `;
    }

    bodyEl.innerHTML = `
      <span class="share-plan-sender-badge">
        <span aria-hidden="true">✓</span>
        <span>${isHe ? 'מחובר עם Google:' : 'Signed in with Google:'} <strong dir="ltr">${escapeHtml(userEmail)}</strong></span>
      </span>
      ${summaryHtml}
      <div class="share-quick-channels">
        <button
          type="button"
          class="btn-share-whatsapp"
          id="btn-share-whatsapp"
          ${state.sharePlanPdfBusy ? 'disabled' : ''}
        >
          <span aria-hidden="true">💬</span>
          <span>${
            state.sharePlanPdfBusy
              ? (isHe ? 'יוצר PDF...' : 'Creating PDF...')
              : (isHe ? 'שתף PDF בוואטסאפ' : 'Share PDF on WhatsApp')
          }</span>
        </button>
        <button
          type="button"
          class="btn-share-copy"
          id="btn-share-download-pdf"
          ${state.sharePlanPdfBusy ? 'disabled' : ''}
        >
          <span aria-hidden="true">📄</span>
          <span>${isHe ? 'הורד PDF מעוצב' : 'Download PDF'}</span>
        </button>
      </div>
      ${pdfNoticeHtml}
      <div class="share-email-divider">${isHe ? 'או שלח אוטומטית במייל (כולל מדריך הזמנה)' : 'Or email automatically (includes booking guide)'}</div>
      <form class="share-email-form" id="share-email-form" novalidate>
        <div class="share-email-field">
          <label for="input-share-email-to">${isHe ? 'נמענים במייל (עד 3 כתובות):' : 'Email recipients (up to 3):'}</label>
          <input
            type="text"
            id="input-share-email-to"
            dir="ltr"
            value="${escapeHtml(recipientVal)}"
            placeholder="name@gmail.com"
            autocomplete="email"
          />
          <span class="share-email-hint">
            ${
              isHe
                ? 'ברירת מחדל: המייל של חשבון ה-Google שלך. אפשר להחליף או להוסיף כתובות (למשל של בן/בת זוג) מופרדות בפסיק.'
                : 'Defaults to your Google account email. You can replace it or add comma-separated emails.'
            }
          </span>
        </div>
        <div class="share-email-field">
          <label for="input-share-email-note">${isHe ? 'הערה אישית (אופציונלי):' : 'Personal note (optional):'}</label>
          <textarea
            id="input-share-email-note"
            maxlength="300"
            placeholder="${isHe ? 'לדוגמה: מה דעתך על הטיול הזה?' : 'e.g., What do you think about this trip?'}"
          >${escapeHtml(noteVal)}</textarea>
        </div>
        <button type="submit" class="btn-share-send-email" id="btn-share-send-email" ${state.sharePlanEmailSending ? 'disabled' : ''}>
          <span aria-hidden="true">✉️</span>
          <span>${
            state.sharePlanEmailSending
              ? (isHe ? 'שולח מייל...' : 'Sending email...')
              : (isHe ? 'שלח תוכנית במייל' : 'Send Plan by Email')
          }</span>
        </button>
        ${statusHtml}
      </form>
    `;
  }

  function openSharePlanModal(proposal, opts) {
    if (!proposal) return;
    const options = opts || {};
    if (state.isBookingHandoffOpen) {
      closeBookingHandoffModal({ restoreFocus: false });
    }
    if (state.isCalendarVisible) {
      setCalendarVisibility(false, { restoreFocus: false });
    }
    if (state.isTuesdayDealOpen) {
      closeTuesdayDealModal({ restoreFocus: false });
    }
    if (state.isProfileSheetOpen) {
      setProfileSheetOpen(false, { restoreFocus: false });
    }
    if (state.isAuthPopoverOpen) {
      setAuthPopoverOpen(false, { restoreFocus: false });
    }
    setDesktopMenuOpen(false);
    if (state.isMobileMoreOpen) {
      setMobileMoreOpen(false);
    }
    if (state.isSearchFiltersOpen) {
      setSearchFiltersOpen(false);
    }
    if (state.isDestPickerOpen) {
      setDestPickerOpen(false);
    }
    if (window.FVP_M6 && typeof window.FVP_M6.closeOverlay === 'function') {
      window.FVP_M6.closeOverlay();
    }
    clearOpenKpiTooltips();
    closeAllCardMoreMenus(null);

    const wasOpen = Boolean(state.isSharePlanOpen);
    const pageScrollbarPx =
      typeof window !== 'undefined' && window.innerWidth >= 768
        ? (document.body.classList.contains('is-sheet-locked')
            ? sharePlanScrollbarPx
            : Math.max(0, window.innerWidth - document.documentElement.clientWidth))
        : 0;

    state.isSharePlanOpen = true;
    state.sharePlanProposal = proposal;
    state.sharePlanEmailSending = false;
    state.sharePlanStatusType = null;
    state.sharePlanStatusHe = '';
    state.sharePlanStatusEn = '';
    state.sharePlanFallbackGmailUrl = '';
    state.sharePlanPdfBusy = false;
    state.sharePlanPdfNoticeHe = '';
    state.sharePlanPdfNoticeEn = '';
    state.sharePlanCopyDone = false;
    state.sharePlanNoteValue = '';
    state.sharePlanRecipientValue =
      state.auth && state.auth.authenticated && state.auth.user && state.auth.user.email
        ? String(state.auth.user.email)
        : '';

    if (!wasOpen) {
      const activeEl = document.activeElement;
      sharePlanOpenerEl =
        options.opener || (activeEl && activeEl !== document.body ? activeEl : null);
    }

    renderSharePlanModalContent();

    const backdrop = document.getElementById('share-plan-backdrop');
    const modal = document.getElementById('share-plan-modal');
    if (backdrop) {
      backdrop.removeAttribute('hidden');
      backdrop.style.display = 'block';
    }
    if (modal) {
      modal.removeAttribute('hidden');
      modal.style.display = 'flex';
      modal.classList.add('is-open');
      modal.setAttribute('role', 'dialog');
      modal.setAttribute('aria-modal', 'true');
    }

    BOOKING_HANDOFF_INERT_SELECTORS.forEach((sel) => {
      const el = document.querySelector(sel);
      if (el) el.setAttribute('inert', '');
    });

    syncBodyScrollLock();
    sharePlanScrollbarPx = pageScrollbarPx;
    if (sharePlanScrollbarPx > 0) {
      const scrollbarSide =
        getComputedStyle(document.documentElement).direction === 'rtl'
          ? 'padding-inline-start'
          : 'padding-inline-end';
      document.body.style.setProperty(scrollbarSide, `${sharePlanScrollbarPx}px`);
    }

    const closeBtn = document.getElementById('btn-close-share-plan');
    if (closeBtn && options.focusContent !== false) {
      setTimeout(() => {
        if (!state.isSharePlanOpen) return;
        closeBtn.focus();
      }, 40);
    }
  }

  function closeSharePlanModal(opts) {
    const options = opts || {};
    const wasOpen = Boolean(state.isSharePlanOpen);
    state.isSharePlanOpen = false;
    state.sharePlanProposal = null;
    state.sharePlanEmailSending = false;

    const backdrop = document.getElementById('share-plan-backdrop');
    const modal = document.getElementById('share-plan-modal');
    if (modal) {
      modal.setAttribute('hidden', '');
      modal.style.display = 'none';
      modal.classList.remove('is-open');
      modal.removeAttribute('role');
      modal.removeAttribute('aria-modal');
    }
    if (backdrop) {
      backdrop.setAttribute('hidden', '');
      backdrop.style.display = 'none';
    }

    BOOKING_HANDOFF_INERT_SELECTORS.forEach((sel) => {
      const el = document.querySelector(sel);
      if (!el) return;
      if (
        state.profileSheetView !== 'travelers' &&
        !state.isCalendarVisible &&
        !state.isBookingHandoffOpen &&
        !state.isTuesdayDealOpen
      ) {
        el.removeAttribute('inert');
      }
    });

    if (
      sharePlanScrollbarPx > 0 &&
      state.profileSheetView !== 'travelers' &&
      !state.isBookingHandoffOpen &&
      !state.isTuesdayDealOpen
    ) {
      document.body.style.removeProperty('padding-inline-start');
      document.body.style.removeProperty('padding-inline-end');
    }
    sharePlanScrollbarPx = 0;

    syncBodyScrollLock();

    if (wasOpen && options.restoreFocus !== false) {
      const activeEl = document.activeElement;
      const focusWasInside =
        !activeEl || activeEl === document.body || Boolean(modal && modal.contains(activeEl));
      if (focusWasInside && sharePlanOpenerEl && document.contains(sharePlanOpenerEl)) {
        sharePlanOpenerEl.focus();
      }
    }
    sharePlanOpenerEl = null;
  }

  /* ==========================================================================
   * El Al Tuesday 50% Points Deal (Asia/Jerusalem Clock, Modal, Paste & R3 Quick-Fill)
   * ========================================================================== */
  const DEFAULT_TUESDAY_DEAL_URL =
    'https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points';

  function getTuesdayNowOverrideParam() {
    if (typeof window !== 'undefined' && window.__FVP_NOW_ISO__) {
      const cand = String(window.__FVP_NOW_ISO__).trim();
      if (cand) return cand;
    }
    try {
      const params = new URLSearchParams(
        (typeof window !== 'undefined' && window.location && window.location.search) || ''
      );
      const qNow = (params.get('now') || params.get('as_of') || '').trim();
      if (qNow) return qNow;
    } catch (_ignore) {
      // Ignore malformed query string
    }
    if (typeof window !== 'undefined' && window.__FVP_REFERENCE_DATE__) {
      const cand = String(window.__FVP_REFERENCE_DATE__).trim();
      if (cand) return cand;
    }
    return null;
  }

  function formatIsoToDdMmYyyy(isoStr) {
    const p = parseIsoParts(String(isoStr || '').slice(0, 10));
    if (!p) return String(isoStr || '');
    return `${String(p.d).padStart(2, '0')}.${String(p.m).padStart(2, '0')}.${p.y}`;
  }

  function formatIsoToDdMmYy(isoStr) {
    const p = parseIsoParts(String(isoStr || '').slice(0, 10));
    if (!p) return String(isoStr || '');
    return `${String(p.d).padStart(2, '0')}.${String(p.m).padStart(2, '0')}.${String(p.y).slice(-2)}`;
  }

  const FULL_MONTHS_HE_WITH_BET = [
    'בינואר', 'בפברואר', 'במרץ', 'באפריל', 'במאי', 'ביוני',
    'ביולי', 'באוגוסט', 'בספטמבר', 'באוקטובר', 'בנובמבר', 'בדצמבר'
  ];

  function formatTuesdayPeriodRange(startIso, endIso, isHe) {
    const s = parseIsoParts(String(startIso || '').slice(0, 10));
    const e = parseIsoParts(String(endIso || '').slice(0, 10));
    if (!s || !e) return '';
    if (isHe) {
      const sMon = FULL_MONTHS_HE_WITH_BET[(s.m - 1) % 12] || '';
      const eMon = FULL_MONTHS_HE_WITH_BET[(e.m - 1) % 12] || '';
      if (s.y === e.y) {
        return `${s.d} ${sMon} – ${e.d} ${eMon} ${e.y}`;
      }
      return `${s.d} ${sMon} ${s.y} – ${e.d} ${eMon} ${e.y}`;
    }
    const sMonEn = SHORT_MONTHS_EN[(s.m - 1) % 12] || '';
    const eMonEn = SHORT_MONTHS_EN[(e.m - 1) % 12] || '';
    if (s.y === e.y) {
      return `${sMonEn} ${s.d} – ${eMonEn} ${e.d}, ${e.y}`;
    }
    return `${sMonEn} ${s.d}, ${s.y} – ${eMonEn} ${e.d}, ${e.y}`;
  }

  function computeClientIsraelClockContext(overrideRaw) {
    const raw = overrideRaw ? String(overrideRaw).trim() : '';
    let israelDate = '';
    let weekday = 0;

    if (/^\d{4}-\d{2}-\d{2}$/.test(raw)) {
      israelDate = raw;
      weekday = utcWeekdayMon0(raw);
    } else {
      let dt = new Date();
      if (raw) {
        const parsed = new Date(raw);
        if (!Number.isNaN(parsed.getTime())) {
          dt = parsed;
        }
      }
      try {
        const fmt = new Intl.DateTimeFormat('en-US', {
          timeZone: 'Asia/Jerusalem',
          weekday: 'short',
          year: 'numeric',
          month: '2-digit',
          day: '2-digit'
        });
        const parts = {};
        fmt.formatToParts(dt).forEach((pt) => {
          parts[pt.type] = pt.value;
        });
        israelDate = `${parts.year}-${parts.month}-${parts.day}`;
        const wdMap = { Mon: 0, Tue: 1, Wed: 2, Thu: 3, Fri: 4, Sat: 5, Sun: 6 };
        weekday = wdMap[parts.weekday] ?? utcWeekdayMon0(israelDate);
      } catch (_intlErr) {
        const y = dt.getUTCFullYear();
        const m = String(dt.getUTCMonth() + 1).padStart(2, '0');
        const d = String(dt.getUTCDate()).padStart(2, '0');
        israelDate = `${y}-${m}-${d}`;
        weekday = utcWeekdayMon0(israelDate);
      }
    }

    const isTuesday = weekday === 1;
    const daysUntilNextTue = isTuesday ? 7 : ((1 - weekday + 7) % 7);
    const nextTuesdayDate = addDaysIso(israelDate, daysUntilNextTue);
    return {
      timezone: 'Asia/Jerusalem',
      israel_date: israelDate,
      israel_weekday: weekday,
      is_tuesday: isTuesday,
      next_tuesday_date: nextTuesdayDate,
      deal_url: DEFAULT_TUESDAY_DEAL_URL,
      has_deal_for_today: false,
      latest_deal_date: null,
      deal: null
    };
  }

  function getEffectiveTuesdayStatus() {
    if (state.tuesdayDealStatus && typeof state.tuesdayDealStatus === 'object') {
      return state.tuesdayDealStatus;
    }
    return computeClientIsraelClockContext(getTuesdayNowOverrideParam());
  }

  function getAvailableSearchSelectCodes() {
    const sel = document.getElementById('select-destination');
    const codes = new Set();
    if (!sel) return codes;
    Array.from(sel.options).forEach((opt) => {
      const v = String(opt.value || '').trim().toUpperCase();
      if (v && v !== 'ANYWHERE') codes.add(v);
    });
    return codes;
  }

  function getTuesdayPeriodDestinationsByCabin(period) {
    const p = period && typeof period === 'object' ? period : {};
    return {
      ECONOMY: Array.isArray(p.economy_destinations) ? p.economy_destinations : [],
      PREMIUM: Array.isArray(p.premium_destinations) ? p.premium_destinations : [],
      BUSINESS: Array.isArray(p.business_destinations) ? p.business_destinations : []
    };
  }

  function getTuesdayDestinationKey(dest) {
    if (!dest || typeof dest !== 'object') return '';
    return String(dest.search_code || dest.city_he || dest.city_en || '').trim().toUpperCase();
  }

  function getTuesdayDealAvailableCabins(deal) {
    const periods = deal && Array.isArray(deal.periods) ? deal.periods : [];
    const present = new Set();
    periods.forEach((period) => {
      const byCabin = getTuesdayPeriodDestinationsByCabin(period);
      CANONICAL_CABINS.forEach((cab) => {
        if (byCabin[cab].length > 0) present.add(cab);
      });
    });
    return CANONICAL_CABINS.filter((cab) => present.has(cab));
  }

  function getTuesdayUniqueCityCounts(deal) {
    const periods = deal && Array.isArray(deal.periods) ? deal.periods : [];
    const sets = {
      ALL: new Set(),
      ECONOMY: new Set(),
      PREMIUM: new Set(),
      BUSINESS: new Set()
    };
    periods.forEach((period) => {
      const byCabin = getTuesdayPeriodDestinationsByCabin(period);
      CANONICAL_CABINS.forEach((cab) => {
        byCabin[cab].forEach((d) => {
          const key = getTuesdayDestinationKey(d);
          if (!key) return;
          sets[cab].add(key);
          sets.ALL.add(key);
        });
      });
    });
    return {
      ALL: sets.ALL.size,
      ECONOMY: sets.ECONOMY.size,
      PREMIUM: sets.PREMIUM.size,
      BUSINESS: sets.BUSINESS.size
    };
  }

  function formatTuesdayCabinLabel(cabin, isHe, withPrefix) {
    const norm = String(cabin || 'ECONOMY').trim().toUpperCase();
    if (isHe) {
      if (norm === 'PREMIUM') return withPrefix ? 'מחלקת פרימיום' : 'פרימיום';
      if (norm === 'BUSINESS') return withPrefix ? 'מחלקת עסקים' : 'עסקים';
      return withPrefix ? 'מחלקת תיירים' : 'תיירים';
    }
    if (norm === 'PREMIUM') return withPrefix ? 'Premium Class' : 'Premium';
    if (norm === 'BUSINESS') return withPrefix ? 'Business Class' : 'Business';
    return withPrefix ? 'Economy Class' : 'Economy';
  }

  function formatTuesdayCabinSummary(cabins, isHe) {
    const list = Array.isArray(cabins)
      ? CANONICAL_CABINS.filter((c) => cabins.includes(c))
      : [];
    if (list.length === 0) return formatTuesdayCabinLabel('ECONOMY', isHe, true);
    if (list.length === 1) return formatTuesdayCabinLabel(list[0], isHe, true);
    const shortLabels = list.map((c) => formatTuesdayCabinLabel(c, isHe, false));
    if (list.length === 2) {
      return isHe
        ? `${shortLabels[0]} ו${shortLabels[1]}`
        : `${shortLabels[0]} & ${shortLabels[1]}`;
    }
    return isHe
      ? `${shortLabels[0]}, ${shortLabels[1]} ו${shortLabels[2]}`
      : `${shortLabels[0]}, ${shortLabels[1]} & ${shortLabels[2]}`;
  }

  function computeTuesdayFlexibleRange(periodStart, periodEnd, israelTodayIso) {
    const rawStart = String(periodStart || '').slice(0, 10);
    const rawEnd = String(periodEnd || '').slice(0, 10);
    const todayIso = String(israelTodayIso || '').slice(0, 10);

    let startIso = rawStart;
    let endIso = rawEnd;

    if (!drpIsIso(startIso)) {
      startIso = drpIsIso(todayIso) ? addDaysIso(todayIso, 7) : getReferenceToday();
      endIso = addDaysIso(startIso, 14);
    } else if (!drpIsIso(endIso) || endIso <= startIso) {
      endIso = addDaysIso(startIso, 5);
    }

    if (drpIsIso(todayIso) && todayIso > startIso && todayIso <= endIso) {
      startIso = todayIso;
      if (endIso <= startIso) {
        endIso = addDaysIso(startIso, 1);
      }
    }

    if (drpDiffDays(startIso, endIso) + 1 > MAX_FLEXIBLE_RANGE_DAYS) {
      endIso = addDaysIso(startIso, MAX_FLEXIBLE_RANGE_DAYS - 1);
    }

    return { startIso, endIso };
  }

  function getPresearchTuesdayTeaserModel(isHe) {
    if (state.hasEverExecutedSearch) {
      return null;
    }
    const info = getEffectiveTuesdayStatus();
    const featureEnabled = !(info && info.feature_enabled === false);
    const isTue = Boolean(info && info.is_tuesday);
    if (!featureEnabled || isTue) {
      return null;
    }

    let daysUntilTue = null;
    if (info && typeof info.israel_weekday === 'number' && Number.isFinite(info.israel_weekday)) {
      daysUntilTue = (1 - info.israel_weekday + 7) % 7;
    } else if (
      info &&
      drpIsIso(String(info.israel_date || '').slice(0, 10)) &&
      drpIsIso(String(info.next_tuesday_date || '').slice(0, 10))
    ) {
      daysUntilTue = drpDiffDays(
        String(info.israel_date).slice(0, 10),
        String(info.next_tuesday_date).slice(0, 10)
      );
    }
    if (!Number.isFinite(daysUntilTue) || daysUntilTue < 1 || daysUntilTue > 6) {
      const fallbackClock = computeClientIsraelClockContext(getTuesdayNowOverrideParam());
      if (fallbackClock.is_tuesday) return null;
      daysUntilTue = (1 - fallbackClock.israel_weekday + 7) % 7;
    }

    const isMonday = daysUntilTue === 1;
    const eyebrow = isHe
      ? (isMonday ? 'מחר שלישי!' : 'כל שלישי')
      : (isMonday ? 'Tomorrow!' : 'Every Tuesday');
    const pill = isHe
      ? (isMonday ? 'מחר!' : (daysUntilTue === 2 ? 'בעוד יומיים' : `בעוד ${daysUntilTue} ימים`))
      : (isMonday ? 'Tomorrow' : `In ${daysUntilTue} days`);
    const hero = isHe ? '50% הנחה בנקודות' : '50% off points';
    const sub = isHe
      ? 'חיפוש מהיר לכל יעדי המבצע כאן'
      : 'Fast search for all deal destinations here';
    const ariaLabel = isHe
      ? `${eyebrow} (${pill}) — ${hero}. ${sub}`
      : `${eyebrow} (${pill}) — ${hero}. ${sub}`;

    return {
      isMonday,
      daysUntilTue,
      eyebrow,
      pill,
      hero,
      sub,
      ariaLabel
    };
  }

  function buildPresearchTuesdayStampHtml(isHe) {
    const model = getPresearchTuesdayTeaserModel(isHe);
    if (!model) return '';
    return `
      <aside
        class="presearch-tuesday-stamp${model.isMonday ? ' is-monday' : ''}"
        id="presearch-tuesday-stamp"
        data-days-until-tuesday="${model.daysUntilTue}"
        aria-label="${escapeHtml(model.ariaLabel)}"
      >
        <div class="presearch-tuesday-stamp-top">
          <span class="presearch-tuesday-stamp-eyebrow">
            <span class="presearch-tuesday-stamp-star" aria-hidden="true">✦</span>
            <span>${escapeHtml(model.eyebrow)}</span>
          </span>
          <span class="presearch-tuesday-stamp-pill">${escapeHtml(model.pill)}</span>
        </div>
        <div class="presearch-tuesday-stamp-hero">${escapeHtml(model.hero)}</div>
        <div class="presearch-tuesday-stamp-sub">${escapeHtml(model.sub)}</div>
      </aside>
    `;
  }

  function syncPresearchTuesdayStamp() {
    const showcaseEl = document.getElementById('presearch-departure-showcase');
    if (!showcaseEl) return;
    const isHe = state.locale === 'he';
    const existing = showcaseEl.querySelector('#presearch-tuesday-stamp');
    const nextHtml = buildPresearchTuesdayStampHtml(isHe);
    if (!nextHtml) {
      if (existing) existing.remove();
      return;
    }
    const tpl = document.createElement('template');
    tpl.innerHTML = nextHtml.trim();
    const nextEl = tpl.content.firstElementChild;
    if (!nextEl) return;
    if (existing) {
      existing.replaceWith(nextEl);
    } else {
      showcaseEl.insertBefore(nextEl, showcaseEl.firstChild);
    }
  }

  function renderTuesdayDealStrip() {
    const stripEl = document.getElementById('tuesday-deal-strip');
    const btnEl = document.getElementById('btn-tuesday-deal');
    const stampValEl = document.getElementById('tuesday-stamp-value');
    const stampDayEl = document.getElementById('tuesday-stamp-day');
    const headlineEl = document.getElementById('tuesday-deal-headline');
    const subcopyEl = document.getElementById('tuesday-deal-subcopy');
    const cueEl = document.getElementById('tuesday-deal-cue');
    if (!stripEl || !btnEl) return;

    const isHe = state.locale === 'he';
    const info = getEffectiveTuesdayStatus();
    const featureEnabled = !(info && info.feature_enabled === false);
    const isTue = Boolean(info && info.is_tuesday);
    const deal =
      featureEnabled &&
      isTue &&
      info &&
      info.deal &&
      Array.isArray(info.deal.periods) &&
      info.deal.periods.length > 0
        ? info.deal
        : null;
    const shouldShowBanner = Boolean(featureEnabled && isTue && deal);

    if (!shouldShowBanner) {
      const hiddenState = !featureEnabled ? 'disabled' : isTue ? 'unsynced' : 'waiting';
      stripEl.setAttribute('data-tuesday-state', hiddenState);
      stripEl.setAttribute('hidden', '');
      stripEl.style.display = 'none';
      btnEl.disabled = true;
      btnEl.setAttribute('aria-disabled', 'true');
      btnEl.setAttribute('aria-expanded', 'false');
      if (state.isTuesdayDealOpen && !featureEnabled) {
        closeTuesdayDealModal({ restoreFocus: false });
      }
      syncPresearchTuesdayStamp();
      return;
    }

    const discountPct = Number((deal && deal.discount_pct) || 50);
    stripEl.removeAttribute('hidden');
    stripEl.style.display = '';
    stripEl.setAttribute('data-tuesday-state', 'active');
    btnEl.disabled = false;
    btnEl.setAttribute('aria-disabled', 'false');
    btnEl.setAttribute('aria-expanded', state.isTuesdayDealOpen ? 'true' : 'false');

    if (stampValEl) stampValEl.textContent = `${discountPct}%`;
    if (stampDayEl) stampDayEl.textContent = isHe ? 'שלישי' : 'TUE';

    const counts = getTuesdayUniqueCityCounts(deal);
    const availableCabins = getTuesdayDealAvailableCabins(deal);
    const cabinSummary = formatTuesdayCabinSummary(availableCabins, isHe);

    if (headlineEl) {
      const destCountHe = counts.ALL === 1 ? 'יעד 1' : `${counts.ALL} יעדים`;
      const destCountEn = counts.ALL === 1 ? '1 destination' : `${counts.ALL} destinations`;
      headlineEl.textContent = isHe
        ? `היום יום שלישי! ${discountPct}% הנחה בנקודות על ${destCountHe}`
        : `It's Tuesday! ${discountPct}% off points on ${destCountEn}`;
    }
    if (subcopyEl) {
      subcopyEl.textContent = isHe
        ? `${cabinSummary} · לחיצה על יעד מציגה מיד את טיסות המבצע הפנויות`
        : `${cabinSummary} · Click any destination to search deal flights immediately`;
    }
    if (cueEl) {
      cueEl.textContent = isHe ? 'ליעדי המבצע ◂' : 'View Deal ▸';
    }
    syncPresearchTuesdayStamp();
  }

  function buildTuesdayPasteFormHtml(isHe) {
    const feedbackHtml =
      state.tuesdayDealFeedbackType && (state.tuesdayDealFeedbackHe || state.tuesdayDealFeedbackEn)
        ? `<div class="tuesday-paste-feedback ${state.tuesdayDealFeedbackType === 'ok' ? 'is-ok' : 'is-error'}" id="tuesday-paste-feedback" role="status">${escapeHtml(
            isHe ? state.tuesdayDealFeedbackHe : state.tuesdayDealFeedbackEn
          )}</div>`
        : '<div class="tuesday-paste-feedback" id="tuesday-paste-feedback" role="status"></div>';

    const labelTxt = isHe
      ? 'הדבקת תוכן עמוד המבצע שהועתק מהדפדפן (Ctrl+A ואז Ctrl+C בעמוד אל על):'
      : 'Paste copied EL AL deal page text from your browser (Ctrl+A then Ctrl+C):';
    const placeholderTxt = isHe
      ? 'הדביקו כאן את טקסט העמוד מאתר אל על (תקופות ההמראה ויעדי המחלקות)...'
      : 'Paste the EL AL weekly points page text here (departure periods and deal destinations)...';
    const submitTxt = state.tuesdayDealSyncing
      ? (isHe ? 'מפענח ושומר...' : 'Parsing & saving...')
      : (isHe ? 'פענח וטען מבצע' : 'Parse & Load Deal');

    return `
      <div class="tuesday-paste-panel">
        <label class="tuesday-paste-label" for="input-tuesday-paste">${escapeHtml(labelTxt)}</label>
        <textarea
          id="input-tuesday-paste"
          class="tuesday-paste-textarea"
          rows="4"
          placeholder="${escapeHtml(placeholderTxt)}"
        >${escapeHtml(state.tuesdayDealPasteDraft || '')}</textarea>
        <div class="tuesday-paste-footer">
          <button
            type="button"
            class="tuesday-paste-submit"
            id="btn-tuesday-paste-submit"
            ${state.tuesdayDealSyncing ? 'disabled' : ''}
          >${escapeHtml(submitTxt)}</button>
          ${feedbackHtml}
        </div>
      </div>
    `;
  }

  function renderTuesdayDealModalContent() {
    const bodyEl = document.getElementById('tuesday-deal-modal-body');
    const eyebrowEl = document.getElementById('tuesday-deal-eyebrow');
    const titleEl = document.getElementById('tuesday-deal-title');
    const metaEl = document.getElementById('tuesday-deal-meta');
    if (!bodyEl) return;

    const isHe = state.locale === 'he';
    const isAdmin = Boolean(state.auth && state.auth.authenticated && state.auth.isAdmin);
    const info = getEffectiveTuesdayStatus();
    const deal = info && info.is_tuesday && info.deal ? info.deal : null;
    const dealUrl = (info && info.deal_url) || DEFAULT_TUESDAY_DEAL_URL;
    const discountPct = Number((deal && deal.discount_pct) || 50);
    const todayFmt = formatIsoToDdMmYyyy((deal && deal.deal_date) || (info && info.israel_date));
    const availableCabins = deal ? getTuesdayDealAvailableCabins(deal) : [];
    const counts = deal
      ? getTuesdayUniqueCityCounts(deal)
      : { ALL: 0, ECONOMY: 0, PREMIUM: 0, BUSINESS: 0 };

    if (
      state.tuesdayDealCabinFilter !== 'ALL' &&
      !availableCabins.includes(state.tuesdayDealCabinFilter)
    ) {
      state.tuesdayDealCabinFilter = 'ALL';
    }

    const cabinSummary =
      availableCabins.length > 0 ? formatTuesdayCabinSummary(availableCabins, isHe) : '';

    if (eyebrowEl) {
      eyebrowEl.textContent = cabinSummary
        ? (isHe
            ? `${discountPct}% הנחה בנקודות · ${cabinSummary}`
            : `${discountPct}% Off Points · ${cabinSummary}`)
        : (isHe
            ? `${discountPct}% הנחה בנקודות · להיום בלבד`
            : `${discountPct}% Off Points · Today Only`);
    }
    if (titleEl) {
      titleEl.textContent = isHe
        ? ((deal && deal.headline_he) || 'מבצע יום שלישי של אל על')
        : 'EL AL Tuesday Points Deal';
    }
    if (metaEl) {
      if (deal) {
        metaEl.textContent = isHe
          ? `תקף לרכישה היום ${todayFmt}`
          : `Valid for purchase today ${todayFmt}`;
      } else {
        metaEl.textContent = isHe
          ? `יום שלישי ${todayFmt} (שעון ישראל)`
          : `Tuesday ${todayFmt} (Israel time)`;
      }
    }

    const openElalTxt = isHe ? 'פתח את עמוד המבצע באל על ↗' : 'Open EL AL Deal Page ↗';
    const refreshTxt = state.tuesdayDealLoading
      ? (isHe ? 'מרענן...' : 'Refreshing...')
      : (isHe ? '🔄 רענן נתונים' : '🔄 Refresh');

    if (deal && Array.isArray(deal.periods) && deal.periods.length > 0) {
      const validCodes = getAvailableSearchSelectCodes();
      const hintTxt = isHe
        ? 'לחצו על כל יעד כדי לראות מיד את טיסות הבונוס במחלקת המבצע'
        : 'Click any destination below to immediately search available bonus flights in the deal cabin';

      let cabinRailHtml = '';
      if (availableCabins.length > 1) {
        const railAria = isHe
          ? 'סינון יעדי המבצע לפי מחלקה'
          : 'Filter deal destinations by cabin';
        const railTabs = [
          {
            key: 'ALL',
            label: isHe ? 'הכל' : 'All',
            count: counts.ALL
          },
          ...availableCabins.map((cab) => ({
            key: cab,
            label: formatTuesdayCabinLabel(cab, isHe, false),
            count: counts[cab] || 0
          }))
        ];
        const railBtnsHtml = railTabs
          .map((tab) => {
            const isActive = state.tuesdayDealCabinFilter === tab.key;
            return `
              <button
                type="button"
                role="tab"
                class="tuesday-cabin-tab${isActive ? ' is-active' : ''}"
                data-tuesday-cabin-filter="${escapeHtml(tab.key)}"
                aria-selected="${isActive ? 'true' : 'false'}"
              >
                <span class="tuesday-cabin-tab-label">${escapeHtml(tab.label)}</span>
                <span class="tuesday-cabin-tab-count" dir="ltr">${tab.count}</span>
              </button>
            `;
          })
          .join('');
        cabinRailHtml = `<div class="tuesday-cabin-rail" role="tablist" aria-label="${escapeHtml(railAria)}">${railBtnsHtml}</div>`;
      }

      const candidateCabins =
        state.tuesdayDealCabinFilter === 'ALL'
          ? CANONICAL_CABINS
          : [state.tuesdayDealCabinFilter];

      const renderDestChipHtml = (d, cabin, pStart, pEnd, pLabel) => {
        const code = d && d.search_code ? String(d.search_code).trim().toUpperCase() : '';
        const isMatched = Boolean(d && d.matched && code && validCodes.has(code));
        const cityDisplay = isHe
          ? String((d && (d.city_he || d.city_en)) || code || '')
          : String((d && (d.city_en || d.city_he)) || code || '');
        const icon = (code && DESTINATION_ICONS[code]) || '✈️';
        const cabinFullLabel = formatTuesdayCabinLabel(cabin, isHe, true);

        if (isMatched) {
          const ariaLbl = isHe
            ? `חיפוש טיסות מבצע אל ${cityDisplay} (${cabinFullLabel}) בתקופה ${pLabel}`
            : `Search deal flights to ${cityDisplay} (${cabinFullLabel}) during ${pLabel}`;
          return `
            <button
              type="button"
              class="tuesday-dest-chip"
              data-tuesday-iata="${escapeHtml(code)}"
              data-tuesday-cabin="${escapeHtml(cabin)}"
              data-tuesday-start="${escapeHtml(pStart)}"
              data-tuesday-end="${escapeHtml(pEnd)}"
              data-tuesday-label="${escapeHtml(cityDisplay)}"
              aria-label="${escapeHtml(ariaLbl)}"
            >
              <span aria-hidden="true">${icon}</span>
              <span>${escapeHtml(cityDisplay)}</span>
            </button>
          `;
        }
        const unmatchedTitle = isHe
          ? 'יעד זה אינו מוגדר עדיין בקטלוג החיפוש'
          : 'Destination not yet in search catalog';
        return `
          <span
            class="tuesday-dest-chip is-unmatched"
            data-tuesday-cabin="${escapeHtml(cabin)}"
            title="${escapeHtml(unmatchedTitle)}"
          >
            <span aria-hidden="true">📍</span>
            <span>${escapeHtml(cityDisplay)}</span>
          </span>
        `;
      };

      const periodsHtml = deal.periods
        .map((period) => {
          const byCabin = getTuesdayPeriodDestinationsByCabin(period);
          const visibleCabins = candidateCabins.filter((cab) => byCabin[cab].length > 0);
          if (visibleCabins.length === 0) return '';

          const pStart = String(period.start_date || '').slice(0, 10);
          const pEnd = String(period.end_date || '').slice(0, 10);
          const pLabel =
            formatTuesdayPeriodRange(pStart, pEnd, isHe) ||
            period.label ||
            `${formatIsoToDdMmYy(pStart)}-${formatIsoToDdMmYy(pEnd)}`;

          const periodUniqueSet = new Set();
          visibleCabins.forEach((cab) => {
            byCabin[cab].forEach((d) => {
              const k = getTuesdayDestinationKey(d);
              if (k) periodUniqueSet.add(k);
            });
          });
          const periodCount = periodUniqueSet.size;
          const countTxt = isHe
            ? (periodCount === 1 ? '1 יעד' : `${periodCount} יעדים`)
            : (periodCount === 1 ? '1 destination' : `${periodCount} destinations`);

          let destinationsSectionHtml = '';
          if (availableCabins.length > 1 && visibleCabins.length > 1) {
            destinationsSectionHtml = visibleCabins
              .map((cab) => {
                const dests = byCabin[cab];
                const laneTitle = formatTuesdayCabinLabel(cab, isHe, false);
                const chipsHtml = dests
                  .map((d) => renderDestChipHtml(d, cab, pStart, pEnd, pLabel))
                  .join('');
                return `
                  <div class="tuesday-cabin-lane" data-cabin="${escapeHtml(cab)}">
                    <div class="tuesday-cabin-lane-header">
                      <span class="tuesday-cabin-lane-title">${escapeHtml(laneTitle)}</span>
                      <span class="tuesday-cabin-lane-count" dir="ltr">(${dests.length})</span>
                    </div>
                    <div class="tuesday-dest-grid">${chipsHtml}</div>
                  </div>
                `;
              })
              .join('');
          } else {
            const singleCab = visibleCabins[0];
            const chipsHtml = byCabin[singleCab]
              .map((d) => renderDestChipHtml(d, singleCab, pStart, pEnd, pLabel))
              .join('');
            destinationsSectionHtml = `<div class="tuesday-dest-grid">${chipsHtml}</div>`;
          }

          return `
            <article class="tuesday-period-card" data-period-start="${escapeHtml(pStart)}" data-period-end="${escapeHtml(pEnd)}">
              <div class="tuesday-period-header">
                <div class="tuesday-period-range-wrap">
                  <span class="tuesday-period-eyebrow">${escapeHtml(isHe ? 'תקופת המראה' : 'Departure period')}</span>
                  <span class="tuesday-period-range" dir="${isHe ? 'rtl' : 'ltr'}">${escapeHtml(pLabel)}</span>
                </div>
                <span class="tuesday-period-count">${escapeHtml(countTxt)}</span>
              </div>
              ${destinationsSectionHtml}
            </article>
          `;
        })
        .join('');

      const updateSummaryTxt = isHe
        ? 'עדכון או טעינה מחדש מהדפדפן (הדבקת תוכן עמוד אל על)'
        : 'Update or reload from browser (paste EL AL page text)';

      const adminRefreshBtnHtml = isAdmin
        ? `<button type="button" class="tuesday-refresh-btn" id="btn-tuesday-refresh">${escapeHtml(refreshTxt)}</button>`
        : '';
      const adminPasteDetailsHtml = isAdmin
        ? `
          <details class="tuesday-paste-details">
            <summary>${escapeHtml(updateSummaryTxt)}</summary>
            ${buildTuesdayPasteFormHtml(isHe)}
          </details>
        `
        : '';

      bodyEl.innerHTML = `
        ${cabinRailHtml}
        <p class="tuesday-quickfill-hint">${escapeHtml(hintTxt)}</p>
        <div class="tuesday-periods-list">${periodsHtml}</div>
        <div class="tuesday-deal-footer-bar">
          <a
            class="tuesday-link-btn"
            href="${escapeHtml(dealUrl)}"
            target="_blank"
            rel="noopener noreferrer"
          >${escapeHtml(openElalTxt)}</a>
          ${adminRefreshBtnHtml}
        </div>
        ${adminPasteDetailsHtml}
      `;
      return;
    }

    // Empty / unloaded Tuesday state
    const emptyTitle = isHe
      ? 'נתוני המבצע של יום שלישי טרם נטענו להיום'
      : "Today's Tuesday deal has not been loaded yet";
    const step1 = isHe
      ? 'פתחו את עמוד המבצע באתר אל על בדפדפן Chrome עם תוסף BonusFlights — התוסף סורק ומסנכרן את המבצע אוטומטית.'
      : 'Open the EL AL weekly points page in Chrome with the BonusFlights extension — it scans and syncs automatically.';
    const step2 = isHe
      ? 'ללא התוסף (או במובייל): פתחו את העמוד, העתיקו את הטקסט (Ctrl+A, Ctrl+C) והדביקו בתיבה למטה לטעינה מיידית.'
      : 'Without the extension (or on mobile): open the page, copy its text (Ctrl+A, Ctrl+C), and paste it below to load immediately.';

    const adminEmptyStepsHtml = isAdmin
      ? `
        <ol class="tuesday-empty-steps">
          <li>${escapeHtml(step1)}</li>
          <li>${escapeHtml(step2)}</li>
        </ol>
      `
      : '';
    const adminEmptyRefreshBtnHtml = isAdmin
      ? `<button type="button" class="tuesday-refresh-btn" id="btn-tuesday-refresh">${escapeHtml(refreshTxt)}</button>`
      : '';
    const adminEmptyPasteHtml = isAdmin ? buildTuesdayPasteFormHtml(isHe) : '';

    bodyEl.innerHTML = `
      <div class="tuesday-empty-state" id="tuesday-empty-state">
        <h3 class="tuesday-empty-title">${escapeHtml(emptyTitle)}</h3>
        ${adminEmptyStepsHtml}
        <div class="tuesday-modal-actions">
          <a
            class="tuesday-link-btn"
            href="${escapeHtml(dealUrl)}"
            target="_blank"
            rel="noopener noreferrer"
          >${escapeHtml(openElalTxt)}</a>
          ${adminEmptyRefreshBtnHtml}
        </div>
      </div>
      ${adminEmptyPasteHtml}
    `;
  }

  function openTuesdayDealModal(opts) {
    const options = opts || {};
    const info = getEffectiveTuesdayStatus();
    if (!info || !info.is_tuesday) return;

    if (state.isBookingHandoffOpen) closeBookingHandoffModal({ restoreFocus: false });
    if (state.isSharePlanOpen) closeSharePlanModal({ restoreFocus: false });
    if (state.isCalendarVisible) setCalendarVisibility(false, { restoreFocus: false });
    if (state.isProfileSheetOpen) setProfileSheetOpen(false, { restoreFocus: false });
    if (state.isAuthPopoverOpen) setAuthPopoverOpen(false, { restoreFocus: false });
    setDesktopMenuOpen(false);
    if (state.isMobileMoreOpen) setMobileMoreOpen(false);
    if (state.isSearchFiltersOpen) setSearchFiltersOpen(false);
    if (state.isDestPickerOpen) setDestPickerOpen(false);
    if (window.FVP_M6 && typeof window.FVP_M6.closeOverlay === 'function') {
      window.FVP_M6.closeOverlay();
    }
    clearOpenKpiTooltips();
    closeAllCardMoreMenus(null);

    const wasOpen = Boolean(state.isTuesdayDealOpen);
    const pageScrollbarPx =
      typeof window !== 'undefined' && window.innerWidth >= 768
        ? (document.body.classList.contains('is-sheet-locked')
            ? tuesdayDealScrollbarPx
            : Math.max(0, window.innerWidth - document.documentElement.clientWidth))
        : 0;

    state.isTuesdayDealOpen = true;
    state.tuesdayDealCabinFilter = 'ALL';
    state.tuesdayDealFeedbackType = null;
    state.tuesdayDealFeedbackHe = '';
    state.tuesdayDealFeedbackEn = '';

    if (!wasOpen) {
      const activeEl = document.activeElement;
      tuesdayDealOpenerEl =
        options.opener || (activeEl && activeEl !== document.body ? activeEl : null);
    }

    renderTuesdayDealStrip();
    renderTuesdayDealModalContent();

    const backdrop = document.getElementById('tuesday-deal-backdrop');
    const modal = document.getElementById('tuesday-deal-modal');
    if (backdrop) {
      backdrop.removeAttribute('hidden');
      backdrop.style.display = 'block';
    }
    if (modal) {
      modal.removeAttribute('hidden');
      modal.style.display = 'flex';
      modal.classList.add('is-open');
      modal.setAttribute('role', 'dialog');
      modal.setAttribute('aria-modal', 'true');
    }

    BOOKING_HANDOFF_INERT_SELECTORS.forEach((sel) => {
      const el = document.querySelector(sel);
      if (el) el.setAttribute('inert', '');
    });

    syncBodyScrollLock();
    tuesdayDealScrollbarPx = pageScrollbarPx;
    if (tuesdayDealScrollbarPx > 0) {
      const scrollbarSide =
        getComputedStyle(document.documentElement).direction === 'rtl'
          ? 'padding-inline-start'
          : 'padding-inline-end';
      document.body.style.setProperty(scrollbarSide, `${tuesdayDealScrollbarPx}px`);
    }

    const closeBtn = document.getElementById('btn-close-tuesday-deal');
    if (closeBtn && options.focusContent !== false) {
      setTimeout(() => {
        if (!state.isTuesdayDealOpen) return;
        closeBtn.focus();
      }, 40);
    }
  }

  function closeTuesdayDealModal(opts) {
    const options = opts || {};
    const wasOpen = Boolean(state.isTuesdayDealOpen);
    state.isTuesdayDealOpen = false;

    const backdrop = document.getElementById('tuesday-deal-backdrop');
    const modal = document.getElementById('tuesday-deal-modal');
    if (modal) {
      modal.setAttribute('hidden', '');
      modal.style.display = 'none';
      modal.classList.remove('is-open');
      modal.removeAttribute('role');
      modal.removeAttribute('aria-modal');
    }
    if (backdrop) {
      backdrop.setAttribute('hidden', '');
      backdrop.style.display = 'none';
    }

    BOOKING_HANDOFF_INERT_SELECTORS.forEach((sel) => {
      const el = document.querySelector(sel);
      if (!el) return;
      if (
        state.profileSheetView !== 'travelers' &&
        !state.isCalendarVisible &&
        !state.isBookingHandoffOpen &&
        !state.isSharePlanOpen
      ) {
        el.removeAttribute('inert');
      }
    });

    if (
      tuesdayDealScrollbarPx > 0 &&
      state.profileSheetView !== 'travelers' &&
      !state.isBookingHandoffOpen &&
      !state.isSharePlanOpen
    ) {
      document.body.style.removeProperty('padding-inline-start');
      document.body.style.removeProperty('padding-inline-end');
    }
    tuesdayDealScrollbarPx = 0;

    syncBodyScrollLock();
    renderTuesdayDealStrip();

    if (wasOpen && options.restoreFocus !== false) {
      const activeEl = document.activeElement;
      const focusWasInside =
        !activeEl || activeEl === document.body || Boolean(modal && modal.contains(activeEl));
      if (focusWasInside && tuesdayDealOpenerEl && document.contains(tuesdayDealOpenerEl)) {
        tuesdayDealOpenerEl.focus();
      }
    }
    tuesdayDealOpenerEl = null;
  }

  async function loadTuesdayDealStatus(opts) {
    const options = opts || {};
    state.tuesdayDealLoading = true;
    const overrideParam = getTuesdayNowOverrideParam();
    const qs = overrideParam ? `?as_of=${encodeURIComponent(overrideParam)}` : '';

    try {
      const data = await apiGet(`/api/v1/elal-tuesday-deal${qs}`);
      if (data && typeof data === 'object') {
        state.tuesdayDealStatus = data;
      }
      if (options.forceFeedback) {
        if (data && data.has_deal_for_today) {
          state.tuesdayDealFeedbackType = 'ok';
          state.tuesdayDealFeedbackHe = '✓ נתוני המבצע של היום עודכנו.';
          state.tuesdayDealFeedbackEn = "✓ Today's deal data refreshed.";
        } else {
          state.tuesdayDealFeedbackType = 'error';
          state.tuesdayDealFeedbackHe = 'טרם נקלטו נתונים להיום — ניתן להדביק כאן את תוכן עמוד אל על.';
          state.tuesdayDealFeedbackEn = "No deal loaded yet for today — paste the EL AL page text below.";
        }
      }
    } catch (_err) {
      if (!state.tuesdayDealStatus) {
        state.tuesdayDealStatus = computeClientIsraelClockContext(overrideParam);
      }
    } finally {
      state.tuesdayDealLoading = false;
      renderTuesdayDealStrip();
      renderAdminBonusSync();
      if (state.isTuesdayDealOpen) {
        renderTuesdayDealModalContent();
      }
    }
    return state.tuesdayDealStatus;
  }

  window.__fvpRefreshTuesdayDeal = loadTuesdayDealStatus;

  async function submitTuesdayDealPaste(rawText) {
    const text = String(rawText || '').trim();
    state.tuesdayDealPasteDraft = text;
    if (!text) {
      state.tuesdayDealFeedbackType = 'error';
      state.tuesdayDealFeedbackHe = 'אנא הדביקו את טקסט עמוד המבצע מאתר אל על לפני השליחה.';
      state.tuesdayDealFeedbackEn = 'Please paste the EL AL deal page text before submitting.';
      renderTuesdayDealModalContent();
      return null;
    }

    state.tuesdayDealSyncing = true;
    state.tuesdayDealFeedbackType = null;
    state.tuesdayDealFeedbackHe = '';
    state.tuesdayDealFeedbackEn = '';
    renderTuesdayDealModalContent();

    try {
      const info = getEffectiveTuesdayStatus();
      const payload = {
        raw_text: text,
        ingestion_method: 'browser_paste',
        source_url: DEFAULT_TUESDAY_DEAL_URL
      };
      // If an explicit test/reference Tuesday date is active and pasted text lacks an explicit date, align deal_date
      if (info && info.is_tuesday && info.israel_date && !/תקף\s+לרכישה/i.test(text)) {
        payload.deal_date = info.israel_date;
      }
      const syncResp = await apiSend('POST', '/api/v1/elal-tuesday-deal/sync', payload);
      state.tuesdayDealPasteDraft = '';
      const savedDealDate = String((syncResp && syncResp.deal && syncResp.deal.deal_date) || '').slice(0, 10);
      const todayIso = String((info && info.israel_date) || '').slice(0, 10);
      if (savedDealDate && todayIso && savedDealDate !== todayIso) {
        const savedFmt = formatIsoToDdMmYyyy(savedDealDate);
        const todayFmt = formatIsoToDdMmYyyy(todayIso);
        state.tuesdayDealFeedbackType = 'error';
        state.tuesdayDealFeedbackHe = `שימו לב: הטקסט שהודבק שייך לתאריך ${savedFmt} ולא להיום (${todayFmt}). הנתונים נשמרו לתאריך ${savedFmt}; יש להדביק את עמוד המבצע העדכני של היום.`;
        state.tuesdayDealFeedbackEn = `Note: Pasted deal is for ${savedFmt}, not today (${todayFmt}). Saved under ${savedFmt}; paste today's updated EL AL deal page.`;
      } else {
        const totalCount =
          typeof syncResp.total_destinations_count === 'number'
            ? syncResp.total_destinations_count
            : (syncResp.economy_destinations_count || 0);
        const syncedCabins =
          Array.isArray(syncResp.available_cabins) && syncResp.available_cabins.length > 0
            ? syncResp.available_cabins
            : (syncResp.deal ? getTuesdayDealAvailableCabins(syncResp.deal) : []);
        const cabinsSuffixHe =
          syncedCabins.length > 0 ? ` (${formatTuesdayCabinSummary(syncedCabins, true)})` : '';
        const cabinsSuffixEn =
          syncedCabins.length > 0 ? ` (${formatTuesdayCabinSummary(syncedCabins, false)})` : '';
        state.tuesdayDealFeedbackType = 'ok';
        state.tuesdayDealFeedbackHe = `✓ נטענו ${syncResp.periods_count || 0} תקופות המראה ו-${totalCount} יעדים${cabinsSuffixHe}.`;
        state.tuesdayDealFeedbackEn = `✓ Loaded ${syncResp.periods_count || 0} departure periods and ${totalCount} destinations${cabinsSuffixEn}.`;
      }
      await loadTuesdayDealStatus();
      return syncResp;
    } catch (err) {
      const errMsg = String((err && err.message) || '');
      const isWaf = /waf|blocked|492|access denied/i.test(errMsg);
      state.tuesdayDealFeedbackType = 'error';
      state.tuesdayDealFeedbackHe = isWaf
        ? 'נראה שהודבק עמוד חסימה של אל על — יש להעתיק את העמוד לאחר טעינה מלאה בדפדפן.'
        : 'לא זוהו תקופות המראה ויעדי מבצע בטקסט שהודבק. ודאו שהועתק תוכן עמוד המבצע המלא.';
      state.tuesdayDealFeedbackEn = isWaf
        ? 'Blocked page detected — copy the EL AL page after it loads completely in your browser.'
        : 'No deal departure periods found in the pasted text. Copy the full deal page content.';
      return null;
    } finally {
      state.tuesdayDealSyncing = false;
      if (state.isTuesdayDealOpen) {
        renderTuesdayDealModalContent();
      }
    }
  }

  function resolveBilingualDestinationCity(code, fallbackLabel) {
    const cleanFallback = String(fallbackLabel || code || '').trim();
    const normCode = String(code || '').trim().toUpperCase();
    const sel = document.getElementById('select-destination');
    const optEl = sel
      ? Array.from(sel.options).find(
          (o) => String(o.value || '').trim().toUpperCase() === normCode
        )
      : null;
    if (!optEl) {
      return { he: cleanFallback, en: cleanFallback };
    }
    const extractCity = (isHe) => {
      const clean = formatDestOptionCleanLabel(optEl, isHe);
      return clean.split(',')[0].split('/')[0].trim() || clean || cleanFallback;
    };
    return {
      he: extractCity(true),
      en: extractCity(false)
    };
  }

  function clearTuesdayPrefillNotice() {
    state.tuesdayPrefillNoticeHe = '';
    state.tuesdayPrefillNoticeEn = '';
    state.tuesdayDealRoundTripOnly = false;
    state.tuesdayPrefillDestinationIata = null;
    state.tuesdayPrefillCabin = null;
    state.tuesdayPrefillStartIso = null;
    state.tuesdayPrefillEndIso = null;
    const noticeEl = document.getElementById('tuesday-prefilled-notice');
    if (noticeEl) {
      noticeEl.textContent = '';
      noticeEl.setAttribute('hidden', '');
    }
  }

  function canPreserveTuesdayRoundTripSearch() {
    if (!state.tuesdayDealRoundTripOnly) return false;
    if (isOneWaySearchMode()) return false;
    if (state.dateSelectionMode !== 'SPECIFIC_DATES') return false;
    const destCodes = getSelectedDestinationCodes();
    if (
      !state.tuesdayPrefillDestinationIata ||
      destCodes.length !== 1 ||
      destCodes[0] !== state.tuesdayPrefillDestinationIata
    ) {
      return false;
    }
    if (state.tuesdayPrefillCabin) {
      const selectedCabins = normalizeSelectedCabins(state.selectedCabins);
      if (selectedCabins.length !== 1 || selectedCabins[0] !== state.tuesdayPrefillCabin) {
        return false;
      }
    }
    const dealStart = state.tuesdayPrefillStartIso;
    const dealEnd = state.tuesdayPrefillEndIso;
    if (drpIsIso(dealStart) && drpIsIso(dealEnd)) {
      let activeStart = null;
      let activeEnd = null;
      if (state.dateWindowMode === 'FLEXIBLE_RANGE') {
        if (drpIsIso(state.flexWindowStart) && drpIsIso(state.flexWindowEnd)) {
          activeStart = state.flexWindowStart;
          activeEnd = state.flexWindowEnd;
        }
      } else {
        const depEl = document.getElementById('input-dep-date');
        const retEl = document.getElementById('input-ret-date');
        const depIso = String((depEl && depEl.value) || '').slice(0, 10);
        const retIso = String((retEl && retEl.value) || depIso).slice(0, 10);
        if (drpIsIso(depIso) && drpIsIso(retIso)) {
          const flexRaw = (document.getElementById('input-flex-days') || {}).value;
          const flexNum = flexRaw === '' || flexRaw === undefined ? 0 : Number(flexRaw);
          const clampedFlex = Number.isFinite(flexNum)
            ? Math.max(0, Math.min(7, Math.round(flexNum)))
            : 0;
          activeStart = clampedFlex > 0 ? addDaysIso(depIso, -clampedFlex) : depIso;
          activeEnd = clampedFlex > 0 ? addDaysIso(retIso, clampedFlex) : retIso;
        }
      }
      if (drpIsIso(activeStart) && drpIsIso(activeEnd)) {
        const spanStart = activeStart <= activeEnd ? activeStart : activeEnd;
        const spanEnd = activeStart <= activeEnd ? activeEnd : activeStart;
        if (spanStart > dealEnd || spanEnd < dealStart) {
          return false;
        }
      }
    }
    return true;
  }

  function showTuesdayPrefillConfirmation(label, code, depIso, retIso, cabin) {
    const isHe = state.locale === 'he';
    const info = getEffectiveTuesdayStatus();
    const discountPct = Number((info && info.deal && info.deal.discount_pct) || 50);
    const cityNames = resolveBilingualDestinationCity(code, label);
    const cabinHe = formatTuesdayCabinLabel(cabin, true, true);
    const cabinEn = formatTuesdayCabinLabel(cabin, false, true);
    const rangeHe = formatTuesdayPeriodRange(depIso, retIso, true) || `${formatIsoToDdMmYyyy(depIso)}–${formatIsoToDdMmYyyy(retIso)}`;
    const rangeEn = formatTuesdayPeriodRange(depIso, retIso, false) || `${formatIsoToDdMmYyyy(depIso)}–${formatIsoToDdMmYyyy(retIso)}`;
    const msgHe = `🏷️ מציג טיסות מבצע יום שלישי ל${cityNames.he} (${cabinHe}) · ${rangeHe} (${discountPct}% הנחה בנקודות · הלוך־חזור בלבד)`;
    const msgEn = `🏷️ Showing Tuesday Deal flights to ${cityNames.en} (${cabinEn}) · ${rangeEn} (${discountPct}% off points · round-trip only)`;
    const msg = isHe ? msgHe : msgEn;

    state.tuesdayPrefillNoticeHe = msgHe;
    state.tuesdayPrefillNoticeEn = msgEn;

    if (window.FVP_M6 && typeof window.FVP_M6.showToast === 'function') {
      window.FVP_M6.showToast(msg, false);
    }

    const targetZone = document.getElementById('zone-results') || document.getElementById('zone-search');
    if (targetZone) {
      let noticeEl = document.getElementById('tuesday-prefilled-notice');
      if (!noticeEl) {
        noticeEl = document.createElement('div');
        noticeEl.id = 'tuesday-prefilled-notice';
        noticeEl.className = 'tuesday-prefilled-notice';
        noticeEl.setAttribute('role', 'status');
      }
      if (!targetZone.contains(noticeEl)) {
        const headerEl = targetZone.querySelector('.zone-header');
        if (headerEl && headerEl.parentNode) {
          headerEl.insertAdjacentElement('afterend', noticeEl);
        } else {
          targetZone.prepend(noticeEl);
        }
      }
      noticeEl.textContent = msg;
      noticeEl.removeAttribute('hidden');

      targetZone.classList.remove('tuesday-prefilled-pulse');
      void targetZone.offsetWidth;
      targetZone.classList.add('tuesday-prefilled-pulse');
      if (tuesdayPrefillPulseTimer) clearTimeout(tuesdayPrefillPulseTimer);
      tuesdayPrefillPulseTimer = setTimeout(() => {
        targetZone.classList.remove('tuesday-prefilled-pulse');
      }, 1500);
    }
  }

  /**
   * R3 Quick-Search: fills destination + flexible period range + cabin filter in `#zone-search`,
   * switches mobile to results, displays confirmation banner & toast, and executes `runVacationSearch()`.
   */
  function applyTuesdayDealToSearchForm(params) {
    const p = params || {};
    const code = String(p.destinationIata || p.search_code || '').trim().toUpperCase();
    const validCodes = getAvailableSearchSelectCodes();
    if (!code || (validCodes.size > 0 && !validCodes.has(code))) {
      return { applied: false, reason: 'UNMATCHED_DESTINATION' };
    }

    const rawCabin = String(p.cabin || 'ECONOMY').trim().toUpperCase();
    const cabin = CANONICAL_CABINS.includes(rawCabin) ? rawCabin : 'ECONOMY';

    closeTuesdayDealModal({ restoreFocus: false });
    if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
      window.FVP_M6.closeDedicatedWorkspace();
    }

    const info = getEffectiveTuesdayStatus();
    const { startIso, endIso } = computeTuesdayFlexibleRange(
      p.periodStart || p.start_date,
      p.periodEnd || p.end_date,
      info && info.israel_date
    );

    setDateMode('SPECIFIC_DATES');
    state.selectedDestinations = [code];
    syncNativeSelectFromDestState();
    renderDestinationMultiSelect();

    state.flexWindowStart = startIso;
    state.flexWindowEnd = endIso;
    state.flexWindowGranularity = 'EXACT_DATES';
    clampFlexNightsToWindow();
    setDateWindowMode('FLEXIBLE_RANGE');
    state.userEditedManualDates = true;

    const depEl = document.getElementById('input-dep-date');
    const retEl = document.getElementById('input-ret-date');
    if (depEl) depEl.value = startIso;
    if (retEl) retEl.value = endIso;
    syncDateRangeTriggers();
    applyCabinFilterForProgrammaticSearch([cabin]);

    if (typeof window !== 'undefined' && window.innerWidth < 1024) {
      setMobileActiveTab('results');
    }

    const label = String(p.destinationLabel || code).trim();
    const rawPeriodEnd = String(p.periodEnd || p.end_date || '').slice(0, 10);
    const dealEndIso =
      drpIsIso(rawPeriodEnd) && rawPeriodEnd >= endIso ? rawPeriodEnd : endIso;
    state.tuesdayDealRoundTripOnly = true;
    state.tuesdayPrefillDestinationIata = code;
    state.tuesdayPrefillCabin = cabin;
    state.tuesdayPrefillStartIso = startIso || null;
    state.tuesdayPrefillEndIso = dealEndIso || null;
    showTuesdayPrefillConfirmation(label, code, startIso, endIso, cabin);

    runVacationSearch({ preserveTuesdayNotice: true });

    if (typeof window !== 'undefined' && window.innerWidth >= 1024) {
      const resultsZone = document.getElementById('zone-results');
      if (resultsZone && typeof resultsZone.scrollIntoView === 'function') {
        resultsZone.scrollIntoView({ behavior: getScrollBehavior(), block: 'start' });
      }
    }

    return {
      applied: true,
      destinationIata: code,
      cabin,
      dateWindowMode: 'FLEXIBLE_RANGE',
      departureDate: startIso,
      returnDate: endIso
    };
  }

  async function submitSharePlanEmail() {
    if (!state.sharePlanProposal || state.sharePlanEmailSending) return;
    if (!state.auth || !state.auth.authenticated) {
      startGoogleSignIn();
      return;
    }
    const toInput = document.getElementById('input-share-email-to');
    const noteInput = document.getElementById('input-share-email-note');
    const rawRecipients = toInput ? String(toInput.value || '').trim() : state.sharePlanRecipientValue;
    const personalNote = noteInput ? String(noteInput.value || '').trim() : state.sharePlanNoteValue;
    state.sharePlanRecipientValue = rawRecipients;
    state.sharePlanNoteValue = personalNote;
    state.sharePlanEmailSending = true;
    state.sharePlanStatusType = null;
    state.sharePlanStatusHe = '';
    state.sharePlanStatusEn = '';
    state.sharePlanFallbackGmailUrl = '';
    renderSharePlanModalContent();

    try {
      const plan = buildSharePlanPayload(state.sharePlanProposal);
      const resp = await apiSend('POST', '/api/v1/share/email', {
        recipients: rawRecipients || (state.auth.user && state.auth.user.email) || '',
        locale: state.locale,
        personal_note: personalNote,
        plan
      });
      const recipsText = Array.isArray(resp.recipients) ? resp.recipients.join(', ') : rawRecipients;
      state.sharePlanStatusType = 'success';
      state.sharePlanStatusHe = `✓ תוכנית החופשה נשלחה בהצלחה אל ${recipsText}`;
      state.sharePlanStatusEn = `✓ Vacation plan emailed successfully to ${recipsText}`;
      state.sharePlanFallbackGmailUrl = '';
    } catch (err) {
      if (err && err.status === 401) {
        await handleSignOut();
        renderSharePlanModalContent();
        return;
      }
      let payload = {};
      if (err && err.bodyText) {
        try {
          payload = JSON.parse(err.bodyText) || {};
        } catch (_parseErr) {
          payload = {};
        }
      }
      const errCode = String(payload.error || '');
      state.sharePlanStatusType = 'error';
      state.sharePlanFallbackGmailUrl = String(payload.fallback_gmail_compose_url || '');
      if (errCode === 'email_not_configured') {
        state.sharePlanStatusHe =
          'שליחת מייל אוטומטית מהשרת עדיין לא הוגדרה (נדרש SMTP). בינתיים אפשר לפתוח ישירות ב-Gmail Compose:';
        state.sharePlanStatusEn =
          'Automatic server email delivery is not configured yet (SMTP required). You can open it directly in Gmail Compose instead:';
      } else if (errCode === 'invalid_recipient' || errCode === 'too_many_recipients') {
        state.sharePlanStatusHe =
          'בדקו שכתובת המייל תקינה (עד 3 כתובות מופרדות בפסיק).';
        state.sharePlanStatusEn =
          'Please enter valid recipient email addresses (up to 3, comma-separated).';
      } else if (errCode === 'rate_limit_exceeded') {
        state.sharePlanStatusHe =
          'הגעת למגבלת שליחת המיילים השעתית. נסו שוב מאוחר יותר או שתפו בוואטסאפ.';
        state.sharePlanStatusEn =
          'Hourly email share limit reached. Please try again later or share via WhatsApp.';
      } else {
        state.sharePlanStatusHe =
          'לא ניתן היה לשלוח את המייל כרגע. ניתן לנסות שוב או לשתף דרך וואטסאפ.';
        state.sharePlanStatusEn =
          'Could not send email right now. Please retry or share via WhatsApp.';
      }
    } finally {
      state.sharePlanEmailSending = false;
      if (state.isSharePlanOpen) {
        renderSharePlanModalContent();
      }
    }
  }

  function resolveBonusDirectionInfo(itineraryObj) {
    const it = itineraryObj || {};
    const rawCov = String(it.bonus_direction_coverage || '').trim().toUpperCase();
    const hasOutRaw =
      it.outbound_bonus_seats !== null &&
      it.outbound_bonus_seats !== undefined &&
      it.outbound_bonus_seats !== '';
    const hasInRaw =
      it.inbound_bonus_seats !== null &&
      it.inbound_bonus_seats !== undefined &&
      it.inbound_bonus_seats !== '';
    const outSeatsNum = hasOutRaw ? Math.max(0, Math.round(Number(it.outbound_bonus_seats) || 0)) : 0;
    const inSeatsNum = hasInRaw ? Math.max(0, Math.round(Number(it.inbound_bonus_seats) || 0)) : 0;
    const outTwoPlus = Boolean(it.outbound_bonus_seats_is_two_plus);
    const inTwoPlus = Boolean(it.inbound_bonus_seats_is_two_plus);

    let coverage = rawCov;
    if (
      coverage !== 'BOTH_DIRECTIONS' &&
      coverage !== 'OUTBOUND_ONLY' &&
      coverage !== 'INBOUND_ONLY' &&
      coverage !== 'NONE'
    ) {
      if (hasOutRaw || hasInRaw) {
        if (outSeatsNum >= 1 && inSeatsNum >= 1) coverage = 'BOTH_DIRECTIONS';
        else if (outSeatsNum >= 1) coverage = 'OUTBOUND_ONLY';
        else if (inSeatsNum >= 1) coverage = 'INBOUND_ONLY';
        else coverage = 'NONE';
      } else {
        const outLegFn = String((it.outbound_legs && it.outbound_legs[0] && it.outbound_legs[0].flight_number) || '').trim();
        const inLegFn = String((it.inbound_legs && it.inbound_legs[0] && it.inbound_legs[0].flight_number) || '').trim();
        const fallbackOut = Boolean(it.outbound_bonus_id) && outLegFn !== 'LY_CASH';
        const fallbackIn = Boolean(it.inbound_bonus_id) && inLegFn !== 'LY_CASH';
        if (fallbackOut && fallbackIn) coverage = 'BOTH_DIRECTIONS';
        else if (fallbackOut) coverage = 'OUTBOUND_ONLY';
        else if (fallbackIn) coverage = 'INBOUND_ONLY';
        else coverage = 'NONE';
      }
    }

    if (coverage === 'NONE') {
      return {
        coverage: 'NONE',
        dirAttr: 'none',
        outbound: { hasBonus: false, seats: 0, twoPlus: false },
        inbound: { hasBonus: false, seats: 0, twoPlus: false }
      };
    }

    const outHasBonus =
      coverage === 'BOTH_DIRECTIONS' || coverage === 'OUTBOUND_ONLY'
        ? (hasOutRaw ? outSeatsNum >= 1 : true)
        : false;
    const inHasBonus =
      coverage === 'BOTH_DIRECTIONS' || coverage === 'INBOUND_ONLY'
        ? (hasInRaw ? inSeatsNum >= 1 : true)
        : false;

    if (!outHasBonus && !inHasBonus) {
      return {
        coverage: 'NONE',
        dirAttr: 'none',
        outbound: { hasBonus: false, seats: 0, twoPlus: false },
        inbound: { hasBonus: false, seats: 0, twoPlus: false }
      };
    }

    const effectiveCov =
      outHasBonus && inHasBonus
        ? 'BOTH_DIRECTIONS'
        : outHasBonus
          ? 'OUTBOUND_ONLY'
          : 'INBOUND_ONLY';
    const dirAttr =
      effectiveCov === 'BOTH_DIRECTIONS'
        ? 'both'
        : effectiveCov === 'OUTBOUND_ONLY'
          ? 'outbound'
          : 'inbound';

    return {
      coverage: effectiveCov,
      dirAttr,
      outbound: {
        hasBonus: outHasBonus,
        seats: outHasBonus ? Math.max(1, outSeatsNum) : 0,
        twoPlus: outHasBonus && outTwoPlus
      },
      inbound: {
        hasBonus: inHasBonus,
        seats: inHasBonus ? Math.max(1, inSeatsNum) : 0,
        twoPlus: inHasBonus && inTwoPlus
      }
    };
  }

  const WEEKDAYS_HE_MON0 = ['יום ב׳', 'יום ג׳', 'יום ד׳', 'יום ה׳', 'יום ו׳', 'שבת', 'יום א׳'];
  const WEEKDAYS_EN_MON0 = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];

  function resolveOneWayState(proposal, itineraryObj, dirInfoOpt) {
    const p = proposal || {};
    const it = itineraryObj || p.itinerary || {};
    const dirInfo = dirInfoOpt || resolveBonusDirectionInfo(it);
    const isOutboundOnly = dirInfo.coverage === 'OUTBOUND_ONLY';
    const isInboundOnly = dirInfo.coverage === 'INBOUND_ONLY';
    const isOneWay = isOutboundOnly || isInboundOnly;
    const oneWayDir = isOutboundOnly ? 'OUTBOUND' : (isInboundOnly ? 'INBOUND' : null);
    const missingAlertDirection = isOutboundOnly
      ? 'INBOUND_ONLY'
      : (isInboundOnly ? 'OUTBOUND_ONLY' : null);
    const flightDateIso = isOutboundOnly
      ? String(p.flight_date || it.flight_date || it.departure_date || '').trim()
      : isInboundOnly
        ? String(p.flight_date || it.flight_date || it.return_date || '').trim()
        : '';
    return {
      isOneWay,
      isOutboundOnly,
      isInboundOnly,
      oneWayDir,
      missingAlertDirection,
      flightDateIso
    };
  }

  function resolveOneWaySingleDayHoliday(flightDateIso, proposal, isHe) {
    const p = proposal || {};
    const direct = isHe ? p.flight_date_holiday_he : p.flight_date_holiday_en;
    if (direct && String(direct).trim()) {
      return String(direct).trim();
    }
    const iso = String(flightDateIso || '').trim();
    if (!parseIsoParts(iso)) return '';
    const hits = detectMergedWorkplaceHolidaysClient(iso, iso);
    if (Array.isArray(hits) && hits.length > 0) {
      const h = hits[0];
      return String(isHe ? (h.short_name_he || h.name_he || '') : (h.short_name_en || h.name_en || '')).trim();
    }
    return '';
  }

  function formatOneWayFlightDateContext(flightDateIso, proposal, isHe) {
    const iso = String(flightDateIso || '').trim();
    const parts = parseIsoParts(iso);
    if (!parts) return iso;
    const wdIdx = utcWeekdayMon0(iso);
    const baseText = isHe
      ? `${WEEKDAYS_HE_MON0[wdIdx] || ''} · ${parts.d} ${FULL_MONTHS_HE_WITH_BET[(parts.m - 1) % 12] || ''}`
      : `${WEEKDAYS_EN_MON0[wdIdx] || ''} · ${SHORT_MONTHS_EN[(parts.m - 1) % 12] || ''} ${parts.d}`;
    const holName = resolveOneWaySingleDayHoliday(iso, proposal, isHe);
    return holName ? `${baseText} (${holName})` : baseText;
  }

  function getRenderableBonusProposals(proposalsList) {
    if (!Array.isArray(proposalsList)) return [];
    return proposalsList.filter((p) => {
      const info = resolveBonusDirectionInfo(p && p.itinerary);
      return info.coverage !== 'NONE';
    });
  }

  function formatBonusDirectionStatement(coverage, isHe) {
    if (coverage === 'BOTH_DIRECTIONS') {
      return isHe ? 'בונוס הלוך וחזור' : 'Bonus both ways';
    }
    if (coverage === 'OUTBOUND_ONLY') {
      return isHe ? 'בונוס בכיוון ההלוך בלבד' : 'Bonus outbound only';
    }
    if (coverage === 'INBOUND_ONLY') {
      return isHe ? 'בונוס בכיוון החזור בלבד' : 'Bonus return only';
    }
    return isHe ? 'אין מושבי בונוס בתאריכים האלה' : 'No bonus seats on these dates';
  }

  function pickWeatherShortDescriptor(wm, isHe) {
    if (!wm) return isHe ? 'נעים' : 'Pleasant';
    const snowIdx = Number(wm.snow_reliability_index || 0);
    const highC = Number(wm.avg_day_high_c ?? wm.avg_max_temp_c ?? 0);
    const rainD = Number(wm.estimated_rain_days_in_trip ?? wm.expected_rain_days_in_trip ?? 0);
    const sunH = Number(wm.sunshine_hours_per_day || 0);
    if (snowIdx >= 0.45 || highC <= 3) return isHe ? 'מושלג וקר' : 'Snowy & cold';
    if (rainD >= 3.0) return isHe ? 'סיכוי לגשם' : 'Rainy spells';
    if (highC >= 22 && sunH >= 7.0 && rainD <= 1.5) return isHe ? 'שמשי ונעים' : 'Sunny & warm';
    if (highC <= 15) return isHe ? 'קריר ובהיר' : 'Cool & crisp';
    return isHe ? 'נעים לטיול' : 'Pleasant';
  }

  function formatDrawerFlightValueHtml(leg, hasBonus, isHe) {
    const fn = leg && leg.flight_number ? String(leg.flight_number).trim() : '';
    if (!hasBonus) {
      const missingText = isHe
        ? 'אין טיסת בונוס בכיוון זה — להשלמה עצמאית'
        : 'No bonus flight on this leg — book separately';
      return `<span class="bf-details-val bf-details-val-muted">${escapeHtml(missingText)}</span>`;
    }
    if (!fn || fn === 'LY_CASH') {
      const fallbackText = isHe ? 'טיסת אל על ישירה' : 'Direct EL AL flight';
      return `<span class="bf-details-val">${escapeHtml(fallbackText)}</span>`;
    }
    const depT = leg.departure_time_local ? String(leg.departure_time_local).slice(0, 5) : '';
    const arrT = leg.arrival_time_local ? String(leg.arrival_time_local).slice(0, 5) : '';
    const timeRange = depT && arrT ? `${depT}–${arrT}` : depT;
    const labelStr = timeRange ? `${fn} · ${timeRange}` : fn;
    return `<span class="bf-details-flight-val" dir="ltr">${escapeHtml(labelStr)}</span>`;
  }

  function renderDetailsDrawerHtml(params) {
    const {
      detailsDrawerId,
      outLeg,
      inLeg,
      dirInfo,
      wm,
      climatePres,
      hasChildrenInSearch,
      p,
      cardProfile,
      schoolMissed,
      rating,
      isZeroWorkday,
      effRatioDisplay,
      isHe
    } = params;

    const isOneWay = Boolean(
      dirInfo && (dirInfo.coverage === 'OUTBOUND_ONLY' || dirInfo.coverage === 'INBOUND_ONLY')
    );
    const outFlightHtml = formatDrawerFlightValueHtml(outLeg, Boolean(dirInfo.outbound && dirInfo.outbound.hasBonus), isHe);
    const inFlightHtml = formatDrawerFlightValueHtml(inLeg, Boolean(dirInfo.inbound && dirInfo.inbound.hasBonus), isHe);

    let weatherDetailHtml = '';
    if (!wm || (climatePres && climatePres.mode === 'MISSING_DATA')) {
      weatherDetailHtml = escapeHtml(
        isHe ? 'אין נתוני אקלים זמינים ליעד זה' : 'Climate data unavailable for this destination'
      );
    } else {
      const highC = Math.round(Number(wm.avg_day_high_c ?? wm.avg_max_temp_c ?? 0));
      const lowC = Math.round(Number(wm.avg_night_low_c ?? wm.avg_min_temp_c ?? 0));
      const sunH = Number(wm.sunshine_hours_per_day || 0).toFixed(1);
      const rainD = Number(wm.estimated_rain_days_in_trip ?? wm.expected_rain_days_in_trip ?? 0).toFixed(1);
      const hasSea = wm.sea_water_temp_c !== null && wm.sea_water_temp_c !== undefined;
      const seaC = hasSea ? Math.round(Number(wm.sea_water_temp_c)) : 0;
      const seaPart = hasSea ? ` · ${seaC}° ${isHe ? 'מי ים' : 'sea'}` : '';
      const mismatchPart =
        climatePres && climatePres.mode === 'STYLE_MISMATCH' && climatePres.label
          ? ` · ${escapeHtml(climatePres.label)}`
          : '';
      weatherDetailHtml = `<strong dir="ltr">${highC}° / ${lowC}°C</strong> · ${escapeHtml(sunH)} ${isHe ? 'שעות שמש' : 'sun hrs'} · ${escapeHtml(rainD)} ${isHe ? 'ימי גשם' : 'rain days'}${seaPart}${mismatchPart}`;
    }

    let schoolRowHtml = '';
    if (hasChildrenInSearch && !isOneWay) {
      const schoolSummaryText =
        schoolMissed === 0
          ? (isHe ? '0 ימי חיסור' : '0 missed days')
          : isHe
            ? (schoolMissed === 1 ? 'יום חיסור 1' : `${schoolMissed} ימי חיסור`)
            : (schoolMissed === 1 ? '1 missed day' : `${schoolMissed} missed days`);
      const schoolCls = schoolMissed === 0 ? 'bf-details-school-ok' : 'bf-details-school-warn';
      const hasPerChildImpact =
        Array.isArray(p && p.per_child_impact) && p.per_child_impact.length > 0;
      const childrenRows = hasPerChildImpact
        ? p.per_child_impact
        : (cardProfile && Array.isArray(cardProfile.children) ? cardProfile.children : []);
      const perChildHtml = childrenRows
        .map((c, ci) => {
          const fwCode = String((c && c.framework_type) || '').trim().toUpperCase();
          const fwLabel =
            (isHe ? FRAMEWORK_SHORT_LABELS_HE[fwCode] : FRAMEWORK_SHORT_LABELS_EN[fwCode]) ||
            fwCode;
          const baseName = isHe ? `ילד/ה ${ci + 1}` : `Child ${ci + 1}`;
          const childTitle = fwLabel ? `${baseName} · ${fwLabel}` : baseName;
          if (!hasPerChildImpact) {
            return `
            <div class="bf-details-child-row">
              <span>${escapeHtml(childTitle)}</span>
            </div>`;
          }
          const cMissed = Number((c && c.bridge_school_days_missed) || 0);
          const cNitz = Number((c && c.nitzanim_days_overlapped) || 0);
          const childNote =
            cMissed === 0
              ? (cNitz > 0
                  ? (isHe ? 'חופשה + ניצנים' : 'Break + Nitzanim')
                  : (isHe ? 'חופשה מלאה' : 'Full school break'))
              : isHe
                ? (cMissed === 1 ? 'יום חיסור 1' : `${cMissed} ימי חיסור`)
                : (cMissed === 1 ? '1 missed day' : `${cMissed} missed days`);
          return `
            <div class="bf-details-child-row">
              <span>${escapeHtml(childTitle)}</span>
              <span>${escapeHtml(childNote)}</span>
            </div>`;
        })
        .join('');
      schoolRowHtml = `
        <div class="bf-details-row bf-details-school">
          <div class="bf-details-line">
            <span class="bf-details-label">🏫 ${isHe ? 'חופשת בית ספר' : 'School break'}</span>
            <span class="${schoolCls}">${escapeHtml(schoolSummaryText)}</span>
          </div>
          ${perChildHtml}
        </div>`;
    }

    const effText = isZeroWorkday
      ? (isHe ? '0 ימי חופש' : '0d off')
      : `×${effRatioDisplay}`;
    const effSpanHtml = isOneWay
      ? ''
      : `<span class="bf-details-eff">(${escapeHtml(isHe ? 'יעילות' : 'efficiency')} <span dir="ltr">${escapeHtml(effText)}</span>)</span>`;

    return `
      <div class="bf-details-section">
        <button
          type="button"
          class="bf-details-toggle"
          aria-expanded="false"
          aria-controls="${escapeHtml(detailsDrawerId)}"
          data-details-toggle="true"
          data-label-closed="${escapeHtml(isHe ? 'פרטים נוספים' : 'More details')}"
          data-label-open="${escapeHtml(isHe ? 'הסתר פרטים נוספים' : 'Hide details')}"
        >
          <span class="bf-details-toggle-main">
            <span class="bf-details-toggle-label">${escapeHtml(isHe ? 'פרטים נוספים' : 'More details')}</span>
            <span class="bf-details-toggle-hint">${escapeHtml(isHe ? '(זמני טיסה, אקלים וציון)' : '(flights, weather & score)')}</span>
          </span>
          <span class="bf-details-chevron" aria-hidden="true">▾</span>
        </button>
        <div class="bf-details-drawer" id="${escapeHtml(detailsDrawerId)}" hidden>
          <div class="bf-details-row bf-details-flights">
            <div class="bf-details-row-eyebrow">${isHe ? 'טיסות אל על' : 'EL AL Flights'}</div>
            <div class="bf-details-line">
              <span class="bf-details-label">🛫 ${isHe ? 'הלוך' : 'Outbound'}</span>
              ${outFlightHtml}
            </div>
            <div class="bf-details-line">
              <span class="bf-details-label">🛬 ${isHe ? 'חזור' : 'Return'}</span>
              ${inFlightHtml}
            </div>
          </div>
          <div class="bf-details-row bf-details-weather">
            <div class="bf-details-line">
              <span class="bf-details-label">🌤️ ${isHe ? 'מזג אוויר' : 'Weather'}</span>
              <span class="bf-details-val">${weatherDetailHtml}</span>
            </div>
          </div>
          ${schoolRowHtml}
          <div class="bf-details-row bf-details-score">
            <div class="bf-details-line">
              <span class="bf-details-label">⭐ ${isHe ? 'דירוג משוקלל' : 'Weighted rating'}</span>
              <span class="bf-details-val">
                <strong class="bf-details-score-val" dir="ltr">${escapeHtml(rating.score10Str)}/10</strong>
                ${effSpanHtml}
              </span>
            </div>
            <div class="bf-details-score-track" aria-hidden="true">
              <div class="bf-details-score-fill rating-tier-${escapeHtml(rating.tierCss)}" data-rating-tier="${escapeHtml(rating.tierKey)}" style="width: ${rating.barPct}%"></div>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  function updateZoneResultsTitle() {
    const zResults = document.getElementById('zone-results-title');
    if (!zResults) return;
    const isHe = state.locale === 'he';
    const count = getRenderableBonusProposals(state.proposals).length;
    const countSuffix = count > 0 ? ` (${count})` : '';
    zResults.textContent = isHe
      ? `תוצאות חיפוש, דירוג חופשות וניצול כרטיסי בונוס${countSuffix}`
      : `Ranked Vacation Proposals & Award Fulfillment${countSuffix}`;
  }

  function pickCompactWeatherIcon(wm) {
    if (!wm) return '🌤️';
    const snowIdx = Number(wm.snow_reliability_index || 0);
    const highC = Number(wm.avg_day_high_c ?? wm.avg_max_temp_c ?? 0);
    const rainD = Number(wm.estimated_rain_days_in_trip ?? wm.expected_rain_days_in_trip ?? 0);
    const sunH = Number(wm.sunshine_hours_per_day || 0);
    if (snowIdx >= 0.45 || highC <= 3) return '❄️';
    if (rainD >= 3.0) return '🌧️';
    if (sunH >= 7.5 && rainD <= 1.2) return '☀️';
    return '🌤️';
  }

  const WEATHER_STYLE_ACTIVITIES_FALLBACK_HE = {
    BEACH_AND_POOL: 'רחצה בחופים מוגנים, בריכות, טיילת חוף ושייט משפחתי רגוע',
    NATURE_TRIP: 'מסלולי הליכה קלים למשפחות, תצפיות פנורמיות ושמורות טבע',
    URBAN_CULTURE: 'שיטוט בעיר העתיקה, מוזיאונים לכל המשפחה, שווקים ובתי קפה',
    FAMILY_ATTRACTIONS_PARKS: 'אקווריומים, מוזיאוני מדע, פארקי חוויה ואטרקציות אינטראקטיביות לילדים',
    SNOW_AND_SKI: 'מדרונות גלישה לכל הרמות, מזחלות שלג, רכבלים ועיירות אלפיניות',
    WINTER_FESTIVE: 'דוכני חורף מוארים, החלקה על הקרח, מדרחובים חגיגיים ומוזיאונים חמימים'
  };

  const WEATHER_STYLE_ACTIVITIES_FALLBACK_EN = {
    BEACH_AND_POOL: 'family beaches, resort pools, waterfront promenades, and calm boat outings',
    NATURE_TRIP: 'scenic family trails, panoramic viewpoints, national parks, and nature reserves',
    URBAN_CULTURE: 'historic old-town walks, interactive museums, local markets, and neighborhood cafes',
    FAMILY_ATTRACTIONS_PARKS: 'theme parks, science museums, zoos, aquariums, and hands-on family attractions',
    SNOW_AND_SKI: 'family ski slopes, snow tubing, alpine cable cars, and cozy mountain villages',
    WINTER_FESTIVE: 'illuminated winter markets, outdoor ice rinks, festive plazas, and warm indoor museums'
  };

  const WEATHER_STYLE_ACTIVITIES_FALLBACK_WORKPLACE_HE = {
    BEACH_AND_POOL: 'רחצה בחופים, בריכות, טיילת חוף ושייט רגוע',
    NATURE_TRIP: 'מסלולי הליכה, תצפיות פנורמיות ושמורות טבע',
    URBAN_CULTURE: 'שיטוט בעיר העתיקה, מוזיאונים, שווקים ובתי קפה',
    FAMILY_ATTRACTIONS_PARKS: 'פארקי חוויה, אקווריומים, מוזיאוני מדע ואטרקציות מובילות',
    SNOW_AND_SKI: 'מדרונות גלישה לכל הרמות, רכבלים ועיירות אלפיניות',
    WINTER_FESTIVE: 'דוכני חורף מוארים, החלקה על הקרח, מדרחובים חגיגיים ומוזיאונים חמימים'
  };

  const WEATHER_STYLE_ACTIVITIES_FALLBACK_WORKPLACE_EN = {
    BEACH_AND_POOL: 'beaches, resort pools, waterfront promenades, and boat outings',
    NATURE_TRIP: 'scenic trails, panoramic viewpoints, national parks, and nature reserves',
    URBAN_CULTURE: 'historic old-town walks, museums, local markets, and neighborhood cafes',
    FAMILY_ATTRACTIONS_PARKS: 'theme parks, science museums, aquariums, and headline attractions',
    SNOW_AND_SKI: 'ski slopes, alpine cable cars, and cozy mountain villages',
    WINTER_FESTIVE: 'illuminated winter markets, outdoor ice rinks, festive plazas, and warm indoor museums'
  };

  function resolveClimateBadgePresentation(p, wm, activeSelectedStyles, isHe) {
    const statusRaw = String(
      (p && p.climate_display_status) ||
        (wm && wm.climate_display_status) ||
        ''
    )
      .trim()
      .toUpperCase();
    const explicitAvail =
      p && typeof p.climate_data_available === 'boolean'
        ? p.climate_data_available
        : wm && typeof wm.climate_data_available === 'boolean'
          ? wm.climate_data_available
          : null;

    if (statusRaw === 'MISSING_DATA' || explicitAvail === false || !wm) {
      return { mode: 'MISSING_DATA', score: null, label: '' };
    }

    const rawHigh = wm.avg_day_high_c ?? wm.avg_max_temp_c ?? wm.avg_high_c;
    const rawScore =
      p && p.weather_suitability_score !== undefined && p.weather_suitability_score !== null
        ? p.weather_suitability_score
        : wm.overall_weather_suitability_score;
    if (
      rawHigh === null ||
      rawHigh === undefined ||
      !Number.isFinite(Number(rawHigh)) ||
      rawScore === null ||
      rawScore === undefined ||
      !Number.isFinite(Number(rawScore))
    ) {
      return { mode: 'MISSING_DATA', score: null, label: '' };
    }

    const scoreNum = Number(rawScore);
    const filteredStyles = (Array.isArray(activeSelectedStyles) ? activeSelectedStyles : [])
      .map((s) => String(s || '').trim().toUpperCase())
      .filter((s) => s && s !== 'ANY');
    const isMismatch =
      statusRaw === 'STYLE_MISMATCH' ||
      (statusRaw === '' && filteredStyles.length > 0 && scoreNum <= 0);

    if (isMismatch) {
      const serverLbl = isHe
        ? ((p && p.climate_status_label_he) || (wm && wm.climate_status_label_he))
        : ((p && p.climate_status_label_en) || (wm && wm.climate_status_label_en));
      let fallbackLbl = isHe ? 'לא בעונה / לא מתאים לסגנון' : 'Off-season / style mismatch';
      if (filteredStyles.length === 1) {
        if (filteredStyles[0] === 'SNOW_AND_SKI') {
          fallbackLbl = isHe ? 'לא מתאים לסקי' : 'Not suited for ski';
        } else if (filteredStyles[0] === 'WINTER_FESTIVE') {
          fallbackLbl = isHe ? 'ללא שווקי חורף' : 'No winter markets';
        } else if (filteredStyles[0] === 'BEACH_AND_POOL') {
          fallbackLbl = isHe ? 'קר לרחצה' : 'Too cool for beach';
        }
      }
      return {
        mode: 'STYLE_MISMATCH',
        score: scoreNum,
        label: String(serverLbl || fallbackLbl).trim()
      };
    }

    return { mode: 'SCORE', score: scoreNum, label: '' };
  }

  function renderWeatherTooltipHtml(tooltipId, wm, cityTitle, wssVal, isHe, isWorkplaceMode, climatePres) {
    if (climatePres && climatePres.mode === 'MISSING_DATA') return '';
    const isStyleMismatch = Boolean(climatePres && climatePres.mode === 'STYLE_MISMATCH');
    const highC = Number(wm.avg_day_high_c ?? wm.avg_max_temp_c ?? 0).toFixed(1);
    const lowC = Number(wm.avg_night_low_c ?? wm.avg_min_temp_c ?? 0).toFixed(1);
    const sunH = Number(wm.sunshine_hours_per_day || 0).toFixed(1);
    const rainD = Number(wm.estimated_rain_days_in_trip ?? wm.expected_rain_days_in_trip ?? 0).toFixed(1);
    const hasSea = wm.sea_water_temp_c !== null && wm.sea_water_temp_c !== undefined;
    const seaC = hasSea ? Number(wm.sea_water_temp_c).toFixed(1) : null;
    const recList = Array.isArray(wm.recommended_vacation_types) ? wm.recommended_vacation_types : [];
    const primaryStyle = String(recList[0] || wm.best_matching_vacation_type || 'URBAN_CULTURE').toUpperCase();

    const sanitizeZeroScore = (txt) => {
      if (!isStyleMismatch || !txt) return txt;
      const replacement = climatePres.label ? `(${climatePres.label})` : '';
      return String(txt)
        .replace(/\(\s*0(?:\.0+)?\s*\/\s*100\s*\)/g, replacement)
        .replace(/\b0(?:\.0+)?\s*\/\s*100\b/g, climatePres.label || '')
        .trim();
    };

    const scoreTailHe = isStyleMismatch
      ? (climatePres.label ? ` (${climatePres.label})` : '')
      : ` (${wssVal.toFixed(0)}/100)`;
    const scoreTailEn = isStyleMismatch
      ? (climatePres.label ? ` (${climatePres.label})` : '')
      : ` (${wssVal.toFixed(0)}/100)`;

    const sanitizeWeatherIata = (txt) => {
      const isIataTok = (tok) => /^[A-Z]{3}$/.test(tok) && !NON_IATA_UPPER_TOKENS.has(tok);
      return String(txt || '')
        .replace(/\s*\(([A-Z]{3}(?:\s*\/\s*[A-Z]{3})*)\)/g, (match, inner) => {
          const tokens = inner.split(/\s*\/\s*/);
          return tokens.every(isIataTok) ? '' : match;
        })
        .replace(/(^|[\s\-–—,(])([A-Z]{3}(?:\s*\/\s*[A-Z]{3})+)\b/g, (match, prefix, group) => {
          const tokens = group.split(/\s*\/\s*/);
          return tokens.every(isIataTok) ? prefix : match;
        })
        .replace(/(^|[\s\-–—/,(])([A-Z]{3})\b/g, (match, prefix, tok) =>
          isIataTok(tok) ? prefix : match
        )
        .replace(/\s+([:.,;!?])/g, (_m, punct) => punct)
        .replace(/\s{2,}/g, ' ')
        .trim();
    };

    const summaryText = sanitizeWeatherIata(
      isHe
        ? (sanitizeZeroScore(wm.weather_summary_he) ||
            `מזג אוויר צפוי: ${highC}°C ביום / ${lowC}°C בלילה${seaC ? `, טמפ׳ ים ${seaC}°C` : ''}, כ-${sunH} שעות שמש ביום וכ-${rainD} ימי גשם משוערים בטיול${scoreTailHe}.`)
        : (sanitizeZeroScore(wm.weather_summary_en) ||
            `Expected weather: ${highC}°C day / ${lowC}°C night${seaC ? `, sea ${seaC}°C` : ''}, about ${sunH}h daily sunshine and about ${rainD} expected rain days${scoreTailEn}.`)
    );

    const fallbackMapHe = isWorkplaceMode
      ? WEATHER_STYLE_ACTIVITIES_FALLBACK_WORKPLACE_HE
      : WEATHER_STYLE_ACTIVITIES_FALLBACK_HE;
    const fallbackMapEn = isWorkplaceMode
      ? WEATHER_STYLE_ACTIVITIES_FALLBACK_WORKPLACE_EN
      : WEATHER_STYLE_ACTIVITIES_FALLBACK_EN;
    const fallbackDefaultEn = isWorkplaceMode
      ? 'local sights and outings'
      : 'local sights and family outings';

    const fallbackStyles = recList.length > 0 ? recList.slice(0, 2) : [primaryStyle];
    const fallbackRecText = isHe
      ? fallbackStyles
          .map((vt) => {
            const code = String(vt || '').toUpperCase();
            const lbl = formatVacationTypeBadge(code);
            const idea = fallbackMapHe[code] || '';
            return idea ? `${lbl} — ${idea}` : lbl;
          })
          .join(' · ')
      : `In ${cityTitle}: ` +
        fallbackStyles
          .map((vt) => {
            const code = String(vt || '').toUpperCase();
            const lbl = formatVacationTypeBadge(code);
            const idea = fallbackMapEn[code] || fallbackDefaultEn;
            return `${lbl} (${idea})`;
          })
          .join(' · ') +
        '.';

    const activityText = sanitizeWeatherIata(
      isHe
        ? (wm.activity_recommendations_he || fallbackRecText)
        : (wm.activity_recommendations_en || fallbackRecText)
    );

    const titleText = isHe
      ? `🌤️ מזג אוויר ומה לעשות ב${cityTitle}`
      : `🌤️ Weather & What to Do in ${cityTitle}`;
    const forecastKicker = isHe ? 'תחזית עונתית:' : 'Seasonal forecast:';
    const activitiesKicker = isHe ? 'מומלץ ביעד במזג אוויר זה:' : 'What to do in this weather:';
    const stylePillsHtml =
      recList.length > 0
        ? `<div class="kpi-tooltip-pills">${recList
            .slice(0, 3)
            .map((vt) => `<span class="kpi-tooltip-pill">${escapeHtml(formatVacationTypeBadge(vt))}</span>`)
            .join('')}</div>`
        : '';

    return `
      <div class="kpi-tooltip weather-tooltip" id="${escapeHtml(tooltipId)}" role="tooltip">
        <strong class="kpi-tooltip-title">${escapeHtml(titleText)}</strong>
        <p class="kpi-tooltip-line"><span class="kpi-tooltip-kicker">${escapeHtml(forecastKicker)}</span> ${escapeHtml(summaryText)}</p>
        <p class="kpi-tooltip-line"><span class="kpi-tooltip-kicker">${escapeHtml(activitiesKicker)}</span> ${escapeHtml(activityText)}</p>
        ${stylePillsHtml}
      </div>
    `;
  }

  function renderKpiTooltipHtml(tooltipId, titleText, calcText, meaningText, isHe) {
    const calcKicker = isHe ? 'איך חושב:' : 'How calculated:';
    const meaningKicker = isHe ? 'משמעות:' : 'Meaning:';
    return `
      <div class="kpi-tooltip" id="${escapeHtml(tooltipId)}" role="tooltip">
        <strong class="kpi-tooltip-title">${escapeHtml(titleText)}</strong>
        <p class="kpi-tooltip-line"><span class="kpi-tooltip-kicker">${escapeHtml(calcKicker)}</span> ${escapeHtml(calcText)}</p>
        <p class="kpi-tooltip-line"><span class="kpi-tooltip-kicker">${escapeHtml(meaningKicker)}</span> ${escapeHtml(meaningText)}</p>
      </div>
    `;
  }

  function renderKpiInfoTriggerHtml(tooltipId, ariaLabel) {
    return `<button type="button" class="kpi-info-trigger" data-tooltip-trigger="true" aria-expanded="false" aria-controls="${escapeHtml(tooltipId)}" aria-label="${escapeHtml(ariaLabel)}"><span aria-hidden="true">ⓘ</span></button>`;
  }

  function renderCtosTooltipHtml(tooltipId, p, hasValNum, fbvsValNum, climatePres, isWorkplaceCard, isHe) {
    const bd = p && p.ctos_breakdown && typeof p.ctos_breakdown === 'object' ? p.ctos_breakdown : null;
    const modeRaw = bd
      ? String(bd.mode || '').toUpperCase()
      : (climatePres && climatePres.mode === 'MISSING_DATA' ? 'NO_CLIMATE_DATA' : 'ANY_WITH_CLIMATE');
    const owCtosState = resolveOneWayState(p, p && p.itinerary, null);
    const isOneWayCtos = Boolean(
      (p && p.is_one_way) ||
        owCtosState.isOneWay ||
        modeRaw.startsWith('ONE_WAY_') ||
        (bd && bd.calendar_weight !== null && bd.calendar_weight !== undefined && Number(bd.calendar_weight) === 0)
    );
    const isMissingClimate =
      (climatePres && climatePres.mode === 'MISSING_DATA') ||
      modeRaw === 'NO_CLIMATE_DATA' ||
      modeRaw === 'ONE_WAY_NO_CLIMATE_DATA';
    const isStyleMismatch = Boolean(climatePres && climatePres.mode === 'STYLE_MISMATCH');

    const calWeight = bd && bd.calendar_weight !== null && bd.calendar_weight !== undefined && Number.isFinite(Number(bd.calendar_weight))
      ? Number(bd.calendar_weight)
      : (isOneWayCtos ? 0 : (isMissingClimate ? 0.55 : 0.45));
    const fltWeight = bd && bd.flight_weight !== null && bd.flight_weight !== undefined && Number.isFinite(Number(bd.flight_weight))
      ? Number(bd.flight_weight)
      : (isOneWayCtos ? (isMissingClimate ? 1.0 : 0.75) : (isMissingClimate ? 0.45 : 0.40));
    const weatherWeight = bd && bd.weather_weight !== null && bd.weather_weight !== undefined && Number.isFinite(Number(bd.weather_weight))
      ? Number(bd.weather_weight)
      : (isOneWayCtos ? (isMissingClimate ? 0 : 0.25) : (isMissingClimate ? 0 : 0.15));

    const calWeightPct = Math.round(calWeight * 100);
    const fltWeightPct = Math.round(fltWeight * 100);
    const weatherWeightPct = Math.round(weatherWeight * 100);

    const calScore = bd && bd.calendar_score !== null && bd.calendar_score !== undefined && Number.isFinite(Number(bd.calendar_score))
      ? Number(bd.calendar_score)
      : Number(hasValNum || 0);
    const fltScore = bd && bd.flight_score !== null && bd.flight_score !== undefined && Number.isFinite(Number(bd.flight_score))
      ? Number(bd.flight_score)
      : Number(fbvsValNum || 0);
    const calContrib = bd && bd.calendar_contribution !== null && bd.calendar_contribution !== undefined && Number.isFinite(Number(bd.calendar_contribution))
      ? Number(bd.calendar_contribution)
      : Math.round(calScore * calWeight * 10) / 10;
    const fltContrib = bd && bd.flight_contribution !== null && bd.flight_contribution !== undefined && Number.isFinite(Number(bd.flight_contribution))
      ? Number(bd.flight_contribution)
      : Math.round(fltScore * fltWeight * 10) / 10;

    const rawWeatherScore = bd && bd.weather_score !== null && bd.weather_score !== undefined
      ? Number(bd.weather_score)
      : (climatePres && climatePres.score !== null ? Number(climatePres.score) : null);
    const hasClimateInFormula =
      !isMissingClimate &&
      modeRaw !== 'NO_CLIMATE_DATA' &&
      modeRaw !== 'ONE_WAY_NO_CLIMATE_DATA' &&
      weatherWeightPct > 0 &&
      rawWeatherScore !== null &&
      Number.isFinite(rawWeatherScore);
    const weatherContrib = bd && bd.weather_contribution !== null && bd.weather_contribution !== undefined && Number.isFinite(Number(bd.weather_contribution))
      ? Number(bd.weather_contribution)
      : (hasClimateInFormula ? Math.round(rawWeatherScore * weatherWeight * 10) / 10 : 0);
    const weatherPenalty = bd && bd.weather_penalty !== null && bd.weather_penalty !== undefined && Number.isFinite(Number(bd.weather_penalty))
      ? Number(bd.weather_penalty)
      : 0;

    const calLabel = isHe
      ? ((bd && bd.calendar_label_he) || (isWorkplaceCard ? 'יעילות ימי חופש מהעבודה' : 'התאמה ללוח חופשות בי"ס'))
      : ((bd && bd.calendar_label_en) || (isWorkplaceCard ? 'Workday Leverage' : 'School Holiday Fit'));
    const fltLabel = isHe ? 'זמינות מושבי בונוס' : 'Bonus Seats';
    const weatherLabel = isHe ? 'התאמת אקלים' : 'Climate Fit';

    const fallbackFormulaHe = isOneWayCtos
      ? (hasClimateInFormula
          ? `${fltWeightPct}% מושבי בונוס + ${weatherWeightPct}% אקלים`
          : '100% מושבי בונוס')
      : (hasClimateInFormula
          ? `${calWeightPct}% ימי חופש + ${fltWeightPct}% מושבי בונוס + ${weatherWeightPct}% אקלים`
          : `${calWeightPct}% ימי חופש + ${fltWeightPct}% מושבי בונוס`);
    const fallbackFormulaEn = isOneWayCtos
      ? (hasClimateInFormula
          ? `${fltWeightPct}% Bonus Seats + ${weatherWeightPct}% Climate`
          : '100% Bonus Seats')
      : (hasClimateInFormula
          ? `${calWeightPct}% Calendar + ${fltWeightPct}% Bonus Seats + ${weatherWeightPct}% Climate`
          : `${calWeightPct}% Calendar + ${fltWeightPct}% Bonus Seats`);
    const formulaText = isHe
      ? ((bd && bd.formula_he) || fallbackFormulaHe)
      : ((bd && bd.formula_en) || fallbackFormulaEn);

    const titleText = isOneWayCtos
      ? (isHe ? '⭐ פירוט ציון טיסת הבונוס' : '⭐ One-Way Bonus Score Breakdown')
      : isHe
        ? (isWorkplaceCard ? '⭐ פירוט ציון מיקסום חופשה' : '⭐ פירוט ציון החופשה')
        : (isWorkplaceCard ? '⭐ Trip Maximization Breakdown' : '⭐ Trip Score Breakdown');

    const calendarRowHtml =
      !isOneWayCtos && calWeightPct > 0
        ? `
          <div class="ctos-breakdown-row">
            <span class="ctos-row-label">${escapeHtml(calLabel)} (${calWeightPct}%)</span>
            <span class="ctos-row-val num" dir="ltr">${calScore.toFixed(1)} (+${calContrib.toFixed(1)})</span>
          </div>`
        : '';

    let weatherRowHtml = '';
    if (hasClimateInFormula) {
      const weatherValHtml = isStyleMismatch
        ? `<span class="ctos-row-mismatch">${escapeHtml(climatePres.label)}</span>`
        : `<span class="ctos-row-val num" dir="ltr">${rawWeatherScore.toFixed(1)} (+${weatherContrib.toFixed(1)})</span>`;
      weatherRowHtml = `
        <div class="ctos-breakdown-row">
          <span class="ctos-row-label">${escapeHtml(weatherLabel)} (${weatherWeightPct}%)</span>
          ${weatherValHtml}
        </div>
      `;
    }

    const penaltyRowHtml =
      hasClimateInFormula && weatherPenalty > 0
        ? `
        <div class="ctos-breakdown-row ctos-breakdown-penalty">
          <span class="ctos-row-label">${escapeHtml(isHe ? 'התאמה עונתית (הפחתה)' : 'Seasonal mismatch adjustment')}</span>
          <span class="ctos-row-val num" dir="ltr">-${weatherPenalty.toFixed(1)}</span>
        </div>
      `
        : '';

    const noClimateNoteHtml = !hasClimateInFormula
      ? `<p class="kpi-tooltip-line ctos-no-climate-note">${escapeHtml(
          isOneWayCtos
            ? (isHe
                ? 'אין נתוני אקלים זמינים ליעד זה — הציון מבוסס על 100% מושבי בונוס בכיוון הקיים.'
                : 'No climate data available for this destination — scored on 100% bonus seat availability for this leg.')
            : (isHe
                ? 'אין נתוני אקלים זמינים ליעד זה — הציון מבוסס על 55% חופש ו-45% מושבי בונוס.'
                : 'No climate data available for this destination — scored on 55% calendar + 45% bonus seats.')
        )}</p>`
      : '';

    return `
      <div class="kpi-tooltip ctos-tooltip" id="${escapeHtml(tooltipId)}" role="tooltip" dir="${isHe ? 'rtl' : 'ltr'}">
        <strong class="kpi-tooltip-title">${escapeHtml(titleText)}</strong>
        <p class="kpi-tooltip-line ctos-formula-line">${escapeHtml(formulaText)}</p>
        <div class="ctos-breakdown-list">
          ${calendarRowHtml}
          <div class="ctos-breakdown-row">
            <span class="ctos-row-label">${escapeHtml(fltLabel)} (${fltWeightPct}%)</span>
            <span class="ctos-row-val num" dir="ltr">${fltScore.toFixed(1)} (+${fltContrib.toFixed(1)})</span>
          </div>
          ${weatherRowHtml}
          ${penaltyRowHtml}
        </div>
        ${noClimateNoteHtml}
      </div>
    `;
  }

  function buildKpiExplanations(p, it, dirInfo, seatedCount, hasVal, schoolMissed, fbvsVal, wpInfo, isHe, leverageInfo) {
    const totalDays = Math.max(1, diffDaysIso(it.departure_date, it.return_date) + 1);
    const wCost = Number((wpInfo && wpInfo.workplace_vacation_days_cost) ?? 0);
    const workdaysStr = Number.isInteger(wCost) ? String(wCost) : wCost.toFixed(1);
    const regWorkCnt = Number((wpInfo && wpInfo.regular_workdays_count) ?? 0);
    const cholWorkCnt = Number((wpInfo && wpInfo.chol_hamoed_workdays_count) ?? 0);
    const freeWorkCnt = Number((wpInfo && wpInfo.holiday_or_weekend_days_count) ?? 0);
    const isWpCard = Boolean(leverageInfo && leverageInfo.isWorkplaceCard);

    let workTitle = isHe ? 'חופשת עבודה (ימי חופש מהעבודה)' : 'Workdays Off (Per Working Traveler)';
    let workCalc = '';
    let workMeaning = '';

    if (isWpCard) {
      workTitle = isHe ? 'חופשת עבודה ויעילות ימי חופש' : 'Workdays Off & Trip Leverage';
      if (leverageInfo.isZeroWorkday) {
        workCalc = isHe
          ? `לוח עבודה ישראלי א׳–ה׳ על פני ${totalDays} ימי טיול: 0 רגילים, 0 חוה״מ, ${freeWorkCnt} סופ״ש/שבתון (0) ← 0 ימי חופש (נחסכו כל ${totalDays} הימים).`
          : `Sun–Thu Israeli workplace calendar over ${totalDays} trip days: 0 regular, 0 Chol HaMoed, ${freeWorkCnt} Fri–Sat/holiday (0) → 0 days off (all ${totalDays} days covered).`;
        workMeaning = isHe
          ? `מקסום מלא — ${totalDays} ימי חופשה ב-0 ימי חופש מהעבודה. יעילות ימי החופש מובילה את הדירוג המשוקלל לצד מושבי הבונוס ואקלים.`
          : `Maximum leverage — ${totalDays} trip days for 0 workdays off. Workday efficiency leads the weighted ranking score alongside award seats and climate.`;
      } else {
        workCalc = isHe
          ? `לוח עבודה ישראלי א׳–ה׳ על פני ${totalDays} ימי טיול: ${regWorkCnt} רגילים (1), ${cholWorkCnt} חוה״מ (0.5), ${freeWorkCnt} סופ״ש/שבתון (0) ← ${workdaysStr} ימי חופש (יחס ×${leverageInfo.effRatioDisplay}, נחסכו ${leverageInfo.savedStr} ימים).`
          : `Sun–Thu Israeli workplace calendar over ${totalDays} trip days: ${regWorkCnt} regular (1), ${cholWorkCnt} Chol HaMoed (0.5), ${freeWorkCnt} Fri–Sat/holiday (0) → ${workdaysStr} days off (×${leverageInfo.effRatioDisplay} ratio, ${leverageInfo.savedStr} saved).`;
        workMeaning = isHe
          ? `כל יום חופש מהעבודה מניב ×${leverageInfo.effRatioDisplay} ימי טיול (${leverageInfo.savedStr} ימים נחסכו בסופ״ש ובחגי המשק). יעילות ימי החופש מובילה את הדירוג המשוקלל לצד מושבי הבונוס ואקלים.`
          : `Each workday off yields ×${leverageInfo.effRatioDisplay} trip days (${leverageInfo.savedStr} days covered by weekends & statutory holidays). Workday efficiency leads the weighted ranking score alongside award seats and climate.`;
      }
    } else {
      workCalc = isHe
        ? `מחושב לפי לוח עבודה ישראלי קבוע א׳–ה׳ על פני ${totalDays} ימי טיול: ${regWorkCnt} ימי עבודה רגילים (1.0), ${cholWorkCnt} ימי חול המועד (0.5), ו-${freeWorkCnt} ימי שישי-שבת וחג שבתון (0) ← ${workdaysStr} ימי חופש לנוסע/ת עובד/ת.`
        : `Computed on the fixed Sun–Thu Israeli workplace calendar across ${totalDays} trip days: ${regWorkCnt} regular workdays (1.0), ${cholWorkCnt} Chol HaMoed half-days (0.5), and ${freeWorkCnt} Fri–Sat/official holiday days (0) → ${workdaysStr} days off per working traveler.`;

      if (wCost === 0) {
        workMeaning = isHe
          ? `ניצול מלא של סופ״ש וחגי שבתון במשק — 0 ימי חופשת עבודה לעובד/ת יחיד/ה עבור ${totalDays} ימי טיול.`
          : `Full weekend and statutory holiday coverage — 0 workplace vacation days needed per working traveler across ${totalDays} trip days.`;
      } else if (freeWorkCnt > 0 || cholWorkCnt > 0) {
        workMeaning = isHe
          ? `ניצול יעיל של סופ״ש ומועדי המשק — נדרשים ${workdaysStr} ימי חופשת עבודה בלבד לעובד/ת יחיד/ה עבור ${totalDays} ימי חופשה (אינו תלוי במספר הטסים).`
          : `Efficient weekend and holiday bridge — requires ${workdaysStr} workplace vacation day(s) per working traveler for a ${totalDays}-day trip (independent of party size).`;
      } else {
        workMeaning = isHe
          ? `התאריכים נופלים על ימי עבודה רגילים במשק — נדרשים ${workdaysStr} ימי חופשת עבודה לעובד/ת יחיד/ה עבור ${totalDays} ימי טיול.`
          : `Dates fall on regular Sun–Thu workdays — requires ${workdaysStr} workplace vacation day(s) per working traveler across ${totalDays} trip days.`;
      }
    }
    const impacts = Array.isArray(p && p.per_child_impact) ? p.per_child_impact : [];
    const fwImpacts = impacts.filter((c) => c && c.framework_type);
    const ccgPct = Math.round(Number((p && p.childcare_coverage_gain) ?? 1) * 100);
    const hasNum = Number(hasVal) || 0;

    const maxSingle = Number((p && p.max_single_child_school_days_missed) || 0);
    const q = state.lastSearchQuery || null;
    const shiftDays =
      p &&
      p.window_set_type === 'SPECIFIC_USER_WINDOW' &&
      q &&
      q.specific_departure_date &&
      q.specific_return_date
        ? Math.abs(diffDaysIso(q.specific_departure_date, it.departure_date)) +
          Math.abs(diffDaysIso(q.specific_return_date, it.return_date))
        : 0;
    const shiftNoteHe =
      shiftDays > 0 ? ` (כולל הפחתה קלה על הזזת גמישות של ${shiftDays} ימים מתאריכי היעד)` : '';
    const shiftNoteEn =
      shiftDays > 0 ? ` (including a minor flex deduction for shifting ${shiftDays} day(s) from requested dates)` : '';

    let fitCalc = '';
    if (fwImpacts.length > 0) {
      fitCalc = isHe
        ? `מחושב על פני ${totalDays} ימי טיול עבור ${fwImpacts.length} ילדים מול לוח משרד החינוך: 65% כיסוי חופשת לימודים, סופ״ש וקייטנות (${ccgPct}% מהטיול) + 35% חפיפה משותפת, בניכוי ימי חיסור (${schoolMissed})${shiftNoteHe}.`
        : `Computed across ${totalDays} trip days for ${fwImpacts.length} school-age children against the MoE calendar: 65% break/weekend/camp coverage (${ccgPct}% of trip) + 35% shared break overlap, minus missed school days (${schoolMissed})${shiftNoteEn}.`;
    } else {
      fitCalc = isHe
        ? `מחושב על פני ${totalDays} ימי טיול מול לוח החופשות הרשמי של משרד החינוך וסופי שבוע${shiftNoteHe}.`
        : `Computed across ${totalDays} trip days against the official MoE break calendar and weekends${shiftNoteEn}.`;
    }

    const missedCalcAddon =
      fwImpacts.length > 0
        ? (isHe
            ? ` בסוגריים: ימי לימודים פעילים (ללא חגים, שישי-שבת וקייטנות) שמוחסרים על ידי ${fwImpacts.length} ילדים (עד ${maxSingle} לילד/ה).`
            : ` In parentheses: active classroom days (excluding breaks, weekends, and camps) missed across ${fwImpacts.length} children (up to ${maxSingle} per child).`)
        : (isHe
            ? ' בסוגריים: ימי לימודים פעילים שמוחסרים (0 ילדים במסגרת חינוכית בהרכב הטסים).'
            : ' In parentheses: active classroom days missed (0 active school frameworks in traveler party).');

    const missedMeaningAddon =
      schoolMissed === 0
        ? (isHe
            ? ' אפס ימי חיסור משנת הלימודים.'
            : ' Zero missed school days.')
        : (isHe
            ? ` סה״כ ${schoolMissed} ימי היעדרות מצטברים (${maxSingle} בפועל לילד/ה).`
            : ` ${schoolMissed} combined child-day absences (${maxSingle} actual day(s) per child).`);

    let fitMeaning = '';
    if (hasNum >= 85) {
      fitMeaning =
        (isHe
          ? `התאמה גבוהה מאוד (${hasVal}/100) — הטיול יושב ברובו על חופשת בית הספר הרשמית וסופי שבוע.`
          : `Excellent fit (${hasVal}/100) — almost the entire trip sits inside official school break dates and weekends.`) +
        missedMeaningAddon;
    } else if (hasNum >= 60) {
      fitMeaning =
        (isHe
          ? `התאמה טובה (${hasVal}/100) — רוב הטיול מכוסה בחופשת לימודים, סופ״ש או קייטנה עם גלישה מתונה לימי לימודים.`
          : `Good fit (${hasVal}/100) — most trip days sit on school break, weekend, or camp dates with modest overlap.`) +
        missedMeaningAddon;
    } else if (hasNum > 0) {
      fitMeaning =
        (isHe
          ? `חפיפה חלקית (${hasVal}/100) — רק חלק מימי הטיול יושבים על חופשת לימודים או סופ״ש, והשאר נופלים על ימי לימודים פעילים.`
          : `Partial overlap (${hasVal}/100) — only part of the trip sits on school break or weekend dates; the rest are active school days.`) +
        missedMeaningAddon;
    } else if (schoolMissed > 0) {
      fitMeaning = isHe
        ? `אין חפיפה לחופשת בית ספר (${hasVal}/100) — התאריכים שנבחרו נופלים במלואם על ימי לימודים רגילים (ללא חופשת משרד החינוך או סופ״ש). סה״כ ${schoolMissed} ימי חיסור מצטברים (${maxSingle} בפועל לילד/ה).`
        : `No school break overlap (${hasVal}/100) — the selected dates fall entirely on regular school days outside official MoE breaks and weekends. ${schoolMissed} combined child-day absences (${maxSingle} actual day(s) per child).`;
    } else {
      fitMeaning = isHe
        ? `מחוץ לחופשות משרד החינוך (${hasVal}/100) — התאריכים הם ימי לימודים רגילים בלוח החינוך (0 חיסורים להרכב הטסים הנוכחי).`
        : `Outside official school breaks (${hasVal}/100) — regular school days on the MoE calendar (0 absences for the current traveler party).`;
    }

    const safeSeated = Math.max(1, Number(seatedCount) || 1);
    const outS = dirInfo.outbound.seats;
    const inS = dirInfo.inbound.seats;
    const outLblHe = !dirInfo.outbound.hasBonus ? '0' : (dirInfo.outbound.twoPlus ? '\u20662+\u2069' : String(outS));
    const inLblHe = !dirInfo.inbound.hasBonus ? '0' : (dirInfo.inbound.twoPlus ? '\u20662+\u2069' : String(inS));
    const outLblEn = !dirInfo.outbound.hasBonus ? '0' : (dirInfo.outbound.twoPlus ? '2+' : String(outS));
    const inLblEn = !dirInfo.inbound.hasBonus ? '0' : (dirInfo.inbound.twoPlus ? '2+' : String(inS));
    const outPct = Math.round(Math.min(1, outS / safeSeated) * 100);
    const inPct = Math.round(Math.min(1, inS / safeSeated) * 100);
    const fbvsNum = Number(fbvsVal) || 0;
    const fbvsStr = fbvsNum.toFixed(1);

    const bonusCalc = isHe
      ? `ממוצע כיסוי מושבי הבונוס הפנויים בשני הכיוונים מול ${safeSeated} נוסעים בעלי מושב: הלוך ${outLblHe} מושבים (${outPct}%) וחזור ${inLblHe} מושבים (${inPct}%) ← ${fbvsStr}/100`
      : `Average open bonus-seat coverage across both legs for ${safeSeated} seated travelers: outbound ${outLblEn} seats (${outPct}%) and return ${inLblEn} seats (${inPct}%) → ${fbvsStr}/100.`;

    let bonusMeaning = '';
    if (fbvsNum >= 100) {
      bonusMeaning = isHe
        ? 'כיסוי בונוס מלא (100/100) — קיימים מספיק מושבי בונוס פתוחים לכל הנוסעים בהלוך ובחזור.'
        : 'Full award seat coverage (100/100) — enough open bonus seats for every seated traveler both ways.';
    } else if (fbvsNum >= 50) {
      bonusMeaning = isHe
        ? `כיסוי בונוס משמעותי (${fbvsStr}/100) — מושבי הבונוס מכסים כיוון מלא או ${isWpCard ? 'חלק מהנוסעים' : 'חלק מהמשפחה'} בשני הכיוונים (בסימון \u20662+\u2069 ייתכן שיש מושבים נוספים).`
        : `Substantial award seat coverage (${fbvsStr}/100) — open bonus seats cover one full leg or ${isWpCard ? 'part of your party' : 'part of the family'} both ways (2+ flights may hold more seats).`;
    } else {
      bonusMeaning = isHe
        ? `כיסוי בונוס חלקי (${fbvsStr}/100) — מספר מושבי הבונוס הפתוחים נמוך ממספר הנוסעים הזקוקים למושב.`
        : `Partial award seat coverage (${fbvsStr}/100) — open bonus seats cover only a fraction of your party's needed seats.`;
    }

    return {
      schoolFit: {
        title: isHe ? 'התאמה לחופשת בית ספר וחיסורים' : 'School Break Fit & Absences',
        calc: fitCalc + missedCalcAddon,
        meaning: fitMeaning
      },
      bonusValue: {
        title: isHe ? 'כדאיות בונוס' : 'Award Value',
        calc: bonusCalc,
        meaning: bonusMeaning
      },
      workdaysCost: {
        title: workTitle,
        calc: workCalc,
        meaning: workMeaning
      }
    };
  }

  /* Desktop with a mouse: the card drops the details drawer. Flight numbers sit under the route endpoints, and
     Save / More shrink to icon buttons in the card header. Phones and touch screens keep the drawer layout. */
  function deskCompactMediaQuery() {
    return '(min-width: 900px) and (hover: hover) and (pointer: fine)';
  }

  function isDeskCompactLayout() {
    try {
      return typeof window.matchMedia === 'function' && window.matchMedia(deskCompactMediaQuery()).matches;
    } catch (_ignore) {
      return false;
    }
  }

  /* Wide card, with a mouse or without: from 900px the workdays / school-break facts and the points figure
     sit in one strip under the route, and the stub keeps the rating, the weather and the booking button.
     Narrower screens keep the facts on the stub and the points figure under the route. */
  function wideCardMediaQuery() {
    return '(min-width: 900px)';
  }

  function isWideCardLayout() {
    try {
      return typeof window.matchMedia === 'function' && window.matchMedia(wideCardMediaQuery()).matches;
    } catch (_ignore) {
      return false;
    }
  }

  /* 'desk' = wide with a mouse, 'wide' = wide without one, 'narrow' = everything else. */
  function resolveCardLayoutKey() {
    if (isDeskCompactLayout()) return 'desk';
    return isWideCardLayout() ? 'wide' : 'narrow';
  }

  function renderRouteFlightLineHtml(leg, hasBonus, isHe) {
    const fn = leg && leg.flight_number ? String(leg.flight_number).trim() : '';
    if (!hasBonus && (!leg || !fn || fn === 'LY_CASH')) {
      return '';
    }
    if (!hasBonus || !fn || fn === 'LY_CASH') {
      const plainText = !hasBonus
        ? (isHe ? 'טיסה רגילה' : 'Regular flight')
        : (isHe ? 'טיסת אל על ישירה' : 'Direct EL AL flight');
      return `<span class="route-flight route-flight-plain">${escapeHtml(plainText)}</span>`;
    }
    const depT = leg.departure_time_local ? String(leg.departure_time_local).slice(0, 5) : '';
    const arrT = leg.arrival_time_local ? String(leg.arrival_time_local).slice(0, 5) : '';
    const timeRange = depT && arrT ? `${depT}–${arrT}` : depT;
    const labelStr = timeRange ? `${fn} · ${timeRange}` : fn;
    return `<span class="route-flight" dir="ltr">${escapeHtml(labelStr)}</span>`;
  }

  /* Bonus seats of one direction, as a small chip beside that direction's date in the route bar. A direction
     without bonus seats gets no chip at all. The count follows the inventory: "2+" for a two-or-more bucket,
     otherwise the number of seats. */
  function renderRouteSeatChipHtml(directionKey, lane, isHe) {
    if (!lane || !lane.hasBonus) return '';
    const seatsNum = Math.max(1, Math.round(Number(lane.seats || 1)));
    const twoPlus = Boolean(lane.twoPlus);
    const countTxt = twoPlus ? '2+' : String(seatsNum);
    const titleTxt =
      directionKey === 'outbound'
        ? (isHe ? 'מושבי בונוס בטיסת ההלוך' : 'Bonus seats on the outbound flight')
        : (isHe ? 'מושבי בונוס בטיסת החזור' : 'Bonus seats on the return flight');
    return `<span class="route-seat-chip" data-direction="${directionKey}" data-seats="${seatsNum}" data-two-plus="${twoPlus ? 'true' : 'false'}" title="${escapeHtml(titleTxt)}"><span class="route-seat-count" dir="ltr">${escapeHtml(countTxt)}</span> <span class="route-seat-unit">${isHe ? 'בונוס' : 'bonus'}</span></span>`;
  }

  function renderMissingLegHtml(cityLabel, missingKind, missingAlertDir, idx, keyAttr, isHe) {
    const isOutboundMissing = missingKind === 'outbound';
    const statusWide = isOutboundMissing
      ? (isHe ? 'אין בונוס בהלוך' : 'No outbound bonus')
      : (isHe ? 'אין בונוס בחזור' : 'No return bonus');
    const statusNarrow = isHe ? '— אין בונוס' : '— No bonus';
    const subWide = isHe ? 'להזמנה נפרדת בתאריך לבחירתך' : 'Book separately on your dates';
    const subNarrow = isHe ? 'להשלמה עצמאית' : 'Book separately';
    const alertWide = isHe ? 'התראה לכיוון זה' : 'Alert for this leg';
    const alertNarrow = isHe ? 'התראה' : 'Alert';
    const alertAria = isOutboundMissing
      ? (isHe ? 'יצירת התראה כשייפתחו מושבי בונוס בכיוון ההלוך' : 'Create an alert for when outbound bonus seats open')
      : (isHe ? 'יצירת התראה כשייפתחו מושבי בונוס בכיוון החזור' : 'Create an alert for when return bonus seats open');

    return `
      <div class="route-empty-leg" data-empty-leg="${escapeHtml(missingKind)}">
        <span class="route-empty-city">${escapeHtml(cityLabel)}</span>
        <span class="route-empty-status">
          <span class="ow-copy-wide">${escapeHtml(statusWide)}</span>
          <span class="ow-copy-narrow">${escapeHtml(statusNarrow)}</span>
        </span>
        <span class="route-empty-sub">
          <span class="ow-copy-wide">${escapeHtml(subWide)}</span>
          <span class="ow-copy-narrow">${escapeHtml(subNarrow)}</span>
        </span>
        <button
          type="button"
          class="route-alert-trigger"
          data-oneway-alert-trigger="true"
          data-missing-direction="${escapeHtml(missingAlertDir)}"
          data-proposal-idx="${idx}"${keyAttr}
          aria-label="${escapeHtml(alertAria)}"
        >
          <span class="route-alert-bell" aria-hidden="true">🔔</span>
          <span class="ow-copy-wide">${escapeHtml(alertWide)}</span>
          <span class="ow-copy-narrow">${escapeHtml(alertNarrow)}</span>
        </button>
      </div>
    `;
  }

  function renderAwardHelpStripHtml(proposalId, isHe, isOpen, _idx, _proposalKey) {
    const pid = String(proposalId || '').trim();
    if (!pid) return '';
    let proposalObj = _proposalKey ? getProposalByKey(_proposalKey) : null;
    if (!proposalObj) {
      const pool = (state.visibleRenderableProposals || []).concat(state.proposals || []);
      proposalObj =
        pool.find((item) => item && resolveProposalIdentity(item, '') === pid) || null;
    }
    const demandTier = String(
      (proposalObj && proposalObj.demand_heat && proposalObj.demand_heat.tier) || ''
    )
      .trim()
      .toUpperCase();
    const isHotOrHigh = demandTier === 'HOT' || demandTier === 'HIGH';
    const freshBanner =
      typeof document !== 'undefined' ? document.getElementById('inventory-freshness-banner') : null;
    const rawSyncedAt =
      (freshBanner && freshBanner.getAttribute('data-inventory-synced-at')) ||
      state.inventoryLastSyncedAt ||
      '';
    const syncTimeText = rawSyncedAt
      ? String(formatAdminIsraelDateTime(rawSyncedAt, true) || '').trim()
      : '';
    const syncParen = syncTimeText ? ` (${syncTimeText})` : '';

    const summaryHtml = isHe
      ? '💡 לא רואים <span class="award-help-tag-inline">בונוס זמין</span> (<span class="award-help-tag-inline" dir="ltr">Award available</span>) באתר אל על?'
      : '💡 Not seeing <span class="award-help-tag-inline" dir="ltr">Award available</span> on EL AL\'s site?';
    const introText = isHe
      ? 'כשהתג לא מופיע, אל על מבקשת יותר נקודות על אותה טיסה. בדרך כלל זו אחת מהסיבות הבאות:'
      : 'When the tag is missing, EL AL asks for more points for the same flight. It\'s usually one of these reasons:';
    const hotReasonHtml = isHotOrHigh
      ? `<li class="award-help-reason-hot">${escapeHtml(
          isHe
            ? `🔥 ביקוש שיא בתאריך הזה: יעד ותקופה אלה מבוקשים במיוחד באתר, ולכן ייתכן שהמושב כבר הוזמן מאז הסנכרון האחרון${syncParen}.`
            : `🔥 High demand for these dates: this route and period are especially popular on the site, so the seat may have been booked since the last sync${syncParen}.`
        )}</li>`
      : '';
    const reason1 = isHe
      ? 'אין מספיק נקודות בחשבון עבור כיוון אחד לנוסע. נקודות שנמצאות בכרטיס האשראי ועוד לא הומרו אינן נספרות.'
      : 'The account doesn\'t have enough points for one direction per traveller. Credit-card points that aren\'t converted yet don\'t count.';
    const reason2 = isHe
      ? 'לא התחברתם לחשבון המתמיד. התג מופיע רק אחרי התחברות (Login).'
      : 'You\'re not signed in to Matmid. The tag appears only after you sign in.';
    const reason3 = isHe
      ? 'חיפשתם לכמה נוסעים יחד. כשיש רק מושב בונוס אחד או שניים, חפשו קודם לנוסע אחד והוסיפו בהדרגה.'
      : 'You searched for several travellers at once. When only one or two bonus seats exist, search for one traveller first and add the others gradually.';
    const syncNoteHtml = !isHotOrHigh
      ? `<p class="award-help-sync-note">${escapeHtml(
          isHe
            ? `🕒 מאגר מושבי הבונוס מתעדכן פעם ביום${syncParen}, ולכן מושב עשוי להיתפס במהלך היום.`
            : `🕒 The bonus seat database syncs once daily${syncParen}, so a seat may be booked during the day.`
        )}</p>`
      : '';
    const alertBtnLabel = isHe
      ? '🔔 הפעל התראה ליעד ותאריכים אלה'
      : '🔔 Set an alert for this route and dates';
    const heatmapBtnLabel = isHe
      ? '🔥 פתח מפת ביקושים (מצא יעדים רגועים יותר)'
      : '🔥 Open demand map (find calmer routes)';
    const propKeyAttr = _proposalKey ? ` data-proposal-key="${escapeHtml(_proposalKey)}"` : '';
    return `
      <details class="award-help-strip" data-award-help-proposal-id="${escapeHtml(pid)}"${isOpen ? ' open' : ''}>
        <summary class="award-help-strip-summary">
          <span class="award-help-strip-label">${summaryHtml}</span>
          <span class="award-help-chevron" aria-hidden="true">▾</span>
        </summary>
        <div class="award-help-strip-body">
          <p class="award-help-strip-intro">${escapeHtml(introText)}</p>
          <ol class="award-help-reasons">
            ${hotReasonHtml}
            <li>${escapeHtml(reason1)}</li>
            <li>${escapeHtml(reason2)}</li>
            <li>${escapeHtml(reason3)}</li>
          </ol>
          ${syncNoteHtml}
          <div class="award-help-actions">
            <button type="button" class="award-help-alert-btn" data-award-help-action="create-alert"${propKeyAttr} data-award-help-proposal-id="${escapeHtml(pid)}">${escapeHtml(alertBtnLabel)}</button>
            <button type="button" class="award-help-heatmap-btn" data-award-help-action="open-heatmap">${escapeHtml(heatmapBtnLabel)}</button>
          </div>
        </div>
      </details>
    `;
  }

  function markOutboundBookingProposal(proposalOrId, sourceCardEl) {
    const propId =
      typeof proposalOrId === 'string'
        ? proposalOrId.trim()
        : resolveProposalIdentity(
            proposalOrId,
            sourceCardEl
              ? (sourceCardEl.getAttribute('data-proposal-id') ||
                 sourceCardEl.getAttribute('data-proposal-key') ||
                 sourceCardEl.getAttribute('data-proposal-idx') ||
                 '')
              : ''
          );
    if (!propId) return;
    const changed = String(state.lastOutboundBookingProposalId || '') !== propId;
    state.lastOutboundBookingProposalId = propId;
    if (changed) {
      state.awardHelpStripOpen = false;
    }

    const isHe = state.locale === 'he';
    const allCards = Array.from(document.querySelectorAll('.proposal-card'));
    allCards.forEach((card) => {
      const cardId = String(card.getAttribute('data-proposal-id') || '').trim();
      const isMatch = cardId ? cardId === propId : card === sourceCardEl;
      const existingStrip = card.querySelector(':scope > details.award-help-strip');
      if (!isMatch) {
        if (existingStrip) existingStrip.remove();
        return;
      }
      if (!existingStrip) {
        const gridEl = card.querySelector(':scope > .proposal-pass-grid');
        if (gridEl) {
          const cardIdx = card.getAttribute('data-proposal-idx');
          const cardKey = card.getAttribute('data-proposal-key') || '';
          gridEl.insertAdjacentHTML(
            'afterend',
            renderAwardHelpStripHtml(propId, isHe, Boolean(state.awardHelpStripOpen), cardIdx, cardKey)
          );
        }
      }
    });
  }

  function formatAwardSeasonLabel(seasonCode, isHe) {
    const s = String(seasonCode || '').trim().toUpperCase();
    if (s === 'WINTER') return isHe ? 'חורף' : 'Winter';
    if (s === 'SUMMER') return isHe ? 'קיץ' : 'Summer';
    if (s === 'MIXED') return isHe ? 'חורף+קיץ' : 'Winter+Summer';
    return '';
  }

  function formatAwardChartDateDdMmYyyy(isoStr) {
    const m = String(isoStr || '').trim().match(/^(\d{4})-(\d{2})-(\d{2})/);
    return m ? `${m[3]}.${m[2]}.${m[1]}` : String(isoStr || '');
  }

  function renderProposalPointsCellHtml(it, tipKey, isHe) {
    const pricing =
      it && it.elal_award_pricing && typeof it.elal_award_pricing === 'object'
        ? it.elal_award_pricing
        : null;
    if (!pricing || !(Number(pricing.active_points) > 0)) {
      return '';
    }
    const isOneWayPricing = isOneWayAwardItinerary(it, pricing);
    const rawActivePts = Math.round(Number(pricing.active_points));
    const regularPts = Math.round(Number(pricing.regular_points || rawActivePts));
    const flycardPts = Math.round(Number(pricing.flycard_points || rawActivePts));
    const rawTier = String(pricing.active_rate_tier || 'MATMID').trim().toUpperCase();
    const tier =
      isOneWayPricing && rawTier === 'FLYCARD_TUESDAY_50' ? 'FLYCARD' : rawTier;
    const tueApplied = isOneWayPricing ? false : Boolean(pricing.tuesday_deal_applied);
    const tueFlycardPts =
      !isOneWayPricing && pricing.tuesday_flycard_points > 0
        ? Math.round(Number(pricing.tuesday_flycard_points))
        : null;
    const targetFlycardPts =
      tueApplied && tueFlycardPts > 0 ? tueFlycardPts : flycardPts;
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    const hasFlycard =
      isAuthed && (tier === 'FLYCARD' || tier === 'FLYCARD_TUESDAY_50');
    const activePts = isOneWayPricing
      ? (hasFlycard ? flycardPts : regularPts)
      : rawActivePts;
    const basis = String(pricing.basis || 'ROUND_TRIP').trim().toUpperCase();
    const isOneWayBasis = basis === 'ONE_WAY';

    const labelText = isHe
      ? (isOneWayBasis ? '🪙 כרטיס בודד · כיוון אחד' : '🪙 כרטיס בודד · הלוך־חזור')
      : (isOneWayBasis ? '🪙 Single ticket · one-way' : '🪙 Single ticket · round-trip');

    let chipHtml = '';
    if (hasFlycard && tueApplied) {
      chipHtml = `<span class="points-chip points-chip-tuesday">${isHe ? '🏷️ -50% שלישי' : '🏷️ -50% Tue'}</span>`;
    } else if (hasFlycard) {
      chipHtml = '<span class="points-chip points-chip-flycard">FLY CARD</span>';
    } else if (isAuthed) {
      const matmidChipLabel = isHe ? 'מתמיד רגיל' : 'Regular Matmid';
      const matmidChipTitle = isHe
        ? 'מוצג תעריף מתמיד רגיל — לחצו להחלפה ל-FLY CARD בפרופיל'
        : 'Showing Regular Matmid rate — click to switch to FLY CARD in profile';
      chipHtml = `<button type="button" class="points-chip points-chip-matmid" data-open-profile-flycard="true" title="${escapeHtml(matmidChipTitle)}">${escapeHtml(matmidChipLabel)}</button>`;
    } else {
      chipHtml = `<span class="points-chip points-chip-season">${escapeHtml(isHe ? 'מתמיד רגיל' : 'Regular Matmid')}</span>`;
    }

    const primaryValHtml = `
                    <strong class="kpi-cell-val points-primary-val">
                      <span class="points-mono-val" dir="ltr">${escapeHtml(activePts.toLocaleString('en-US'))}</span>
                      <span class="points-unit">${isHe ? 'נק׳' : 'pts'}</span>
                      <span class="points-taxes-note">${isHe ? '+ מיסי נמל' : '+ taxes'}</span>
                    </strong>`;

    let stripHtml = '';
    if (!isAuthed) {
      const targetFmt = escapeHtml(targetFlycardPts.toLocaleString('en-US'));
      const nudgeLabelHtml =
        tueApplied && tueFlycardPts > 0
          ? (isHe
              ? `למחזיקי FLY CARD (מבצע שלישי): <span class="num" dir="ltr">${targetFmt}</span> נק׳`
              : `FLY CARD holders (Tuesday deal): <span class="num" dir="ltr">${targetFmt}</span> pts`)
          : (isHe
              ? `למחזיקי FLY CARD: <span class="num" dir="ltr">${targetFmt}</span> נק׳`
              : `FLY CARD holders: <span class="num" dir="ltr">${targetFmt}</span> pts`);
      const nudgeTitle = isHe
        ? 'התחברות עם Google להצגת תעריפי FLY CARD'
        : 'Sign in with Google to show FLY CARD rates';
      stripHtml = `
                    <button type="button" class="points-flycard-subtle-note" data-guest-flycard-cta="true" data-flycard-points="${targetFlycardPts}" title="${escapeHtml(nudgeTitle)}">${nudgeLabelHtml}</button>`;
    } else {
      const bal = Math.max(
        0,
        Math.round(Number((state.profile && state.profile.matmid_points_balance) || 0))
      );
      const coversCnt = bal >= activePts && activePts > 0 ? Math.floor(bal / activePts) : 0;
      if (coversCnt > 0) {
        const coversTxt = isHe
          ? (coversCnt === 1
              ? 'היתרה מספיקה לכרטיס 1'
              : `היתרה מספיקה ל-<span class="num" dir="ltr">${coversCnt}</span> כרטיסים`)
          : (coversCnt === 1
              ? 'Balance covers 1 ticket'
              : `Balance covers <span class="num" dir="ltr">${coversCnt}</span> tickets`);
        stripHtml = `
                    <div class="points-balance-cover-note">${coversTxt}</div>`;
      }
    }

    const legParts = [];
    if (pricing.outbound_leg && Number(pricing.outbound_leg.regular_points) > 0) {
      const ol = pricing.outbound_leg;
      const olPts = hasFlycard
        ? (!isOneWayPricing && ol.tuesday_deal_applied && ol.tuesday_flycard_points > 0
            ? ol.tuesday_flycard_points
            : ol.flycard_points)
        : ol.regular_points;
      legParts.push(
        isHe
          ? `הלוך ${ol.iata} (${formatAwardSeasonLabel(ol.season, true)}): ${Math.round(Number(olPts)).toLocaleString('en-US')} נק׳`
          : `Out ${ol.iata} (${formatAwardSeasonLabel(ol.season, false)}): ${Math.round(Number(olPts)).toLocaleString('en-US')} pts`
      );
    }
    if (pricing.inbound_leg && Number(pricing.inbound_leg.regular_points) > 0) {
      const il = pricing.inbound_leg;
      const ilPts = hasFlycard
        ? (!isOneWayPricing && il.tuesday_deal_applied && il.tuesday_flycard_points > 0
            ? il.tuesday_flycard_points
            : il.flycard_points)
        : il.regular_points;
      legParts.push(
        isHe
          ? `חזור ${il.iata} (${formatAwardSeasonLabel(il.season, true)}): ${Math.round(Number(ilPts)).toLocaleString('en-US')} נק׳`
          : `Ret ${il.iata} (${formatAwardSeasonLabel(il.season, false)}): ${Math.round(Number(ilPts)).toLocaleString('en-US')} pts`
      );
    }
    const validUntilFmt = formatAwardChartDateDdMmYyyy(pricing.chart_valid_until);
    const tipIdPts = `kpi-tip-points-${tipKey}`;
    const tipTitle = isHe
      ? 'תעריף כרטיס בונוס רשמי של אל על'
      : 'Official EL AL Bonus Ticket Rate';
    const tipCalc =
      legParts.length > 0
        ? (isHe
            ? `${legParts.join(' + ')}${validUntilFmt ? ` · בתוקף עד ${validUntilFmt}` : ''}`
            : `${legParts.join(' + ')}${validUntilFmt ? ` · valid until ${validUntilFmt}` : ''}`)
        : (isHe
            ? `לפי תעריף אל על הרשמי${validUntilFmt ? ` (עד ${validUntilFmt})` : ''}`
            : `Based on official EL AL chart${validUntilFmt ? ` (until ${validUntilFmt})` : ''}`);
    const tipMeaning = isHe
      ? 'כולל הושבה וכבודה · לפי תעריף אל על הרשמי · לא כולל מיסי נמל ואגרות.'
      : 'Includes seat & baggage · based on official EL AL chart · excludes airport taxes & fees.';
    const pointsTooltipHtml = renderKpiTooltipHtml(
      tipIdPts,
      tipTitle,
      tipCalc,
      tipMeaning,
      isHe
    );
    const pointsInfoTriggerHtml = renderKpiInfoTriggerHtml(
      tipIdPts,
      isHe ? 'מידע על נקודות בונוס' : 'Bonus points details'
    );

    return `
                  <div class="score-pill kpi-cell kpi-cell-points" data-kpi="bonus-points" data-points-tier="${escapeHtml(tier)}" data-active-points="${activePts}" tabindex="0" aria-describedby="${escapeHtml(tipIdPts)}">
                    <div class="kpi-cell-head">
                      <span class="kpi-cell-label">${escapeHtml(labelText)}</span>
                      ${chipHtml}
                      <span class="kpi-cell-head-end">${pointsInfoTriggerHtml}</span>
                    </div>${primaryValHtml}${stripHtml}
                    ${pointsTooltipHtml}
                  </div>`;
  }

  function renderProposalCardHtml(p, opts) {
    if (!p || typeof p !== 'object') return '';
    const options = opts || {};
    const isHe = state.locale === 'he';
    const idx = Number.isInteger(options.idx) ? options.idx : 0;
    const proposalKey = options.proposalKey ? String(options.proposalKey) : '';
    if (proposalKey) {
      registerProposal(proposalKey, p);
    }
    const keyAttr = proposalKey ? ` data-proposal-key="${escapeHtml(proposalKey)}"` : '';
    const propId = resolveProposalIdentity(p, proposalKey || String(idx));
    const propIdAttr = propId ? ` data-proposal-id="${escapeHtml(propId)}"` : '';
    const tipKey = options.idPrefix ? `${String(options.idPrefix)}-${idx}` : `${idx}`;
    const extraClass = options.extraClass ? ` ${String(options.extraClass).trim()}` : '';
    const it = p.itinerary || {};
    const dirInfo = resolveBonusDirectionInfo(it);
    const ow = resolveOneWayState(p, it, dirInfo);
    const wm = p.weather_metrics || null;
    const activeStyles =
      options.idPrefix === 'fav'
        ? []
        : ((state.lastSearchQuery && state.lastSearchQuery.preferred_vacation_types) ||
            state.selectedVacationTypes ||
            []);
    const climatePres = resolveClimateBadgePresentation(p, wm, activeStyles, isHe);
    const wssVal = climatePres.score !== null ? Number(climatePres.score) : 0;

    const cardDestCodeUpper = String(it.destination_iata || '').trim().toUpperCase();
    const cardRetOrigCodeUpper = String(it.return_origin_iata || cardDestCodeUpper).trim().toUpperCase();
    const isDegradedOpenJawInbound = Boolean(
      ow.isInboundOnly &&
        cardRetOrigCodeUpper &&
        cardDestCodeUpper &&
        cardRetOrigCodeUpper !== cardDestCodeUpper
    );
    const effectiveOwDestCode = isDegradedOpenJawInbound ? cardRetOrigCodeUpper : cardDestCodeUpper;
    const destIcon =
      DESTINATION_ICONS[effectiveOwDestCode] ||
      DESTINATION_ICONS[CARD_AIRPORT_TO_METRO[effectiveOwDestCode]] ||
      '✈️';
    const rawCityTitle = isDegradedOpenJawInbound
      ? ''
      : (isHe
          ? (it.destination_city_he || '')
          : (it.destination_city_en || it.destination_city || ''));
    const cleanedCityTitle = stripIataFromCityLabel(rawCityTitle, effectiveOwDestCode);
    const cityTitle =
      cleanedCityTitle || resolveLocalizedCityShortName(effectiveOwDestCode, '', '', isHe);

    const cardProfile = state.lastSearchProfile || state.profile;
    const hasChildrenInSearch =
      Array.isArray(p && p.per_child_impact) && p.per_child_impact.length > 0
        ? true
        : state.lastSearchProfile
          ? Array.isArray(state.lastSearchProfile.children) &&
            state.lastSearchProfile.children.length > 0
          : Array.isArray(state.profile && state.profile.children) &&
            state.profile.children.length > 0;
    const isWorkplaceCard = !hasChildrenInSearch;

    let topStyleChipHtml = '';
    let stubWeatherHtml = '';
    if (wm && climatePres.mode !== 'MISSING_DATA') {
      const recList = wm.recommended_vacation_types || [];
      if (recList.length > 0) {
        topStyleChipHtml = `<span class="weather-badge-tag">${escapeHtml(formatVacationTypeBadge(recList[0]))}</span>`;
      }
      const wIcon = pickCompactWeatherIcon(wm);
      const highC = Math.round(Number(wm.avg_day_high_c ?? wm.avg_max_temp_c ?? 0));
      const lowC = Math.round(Number(wm.avg_night_low_c ?? wm.avg_min_temp_c ?? 0));
      const sunH = Number(wm.sunshine_hours_per_day || 0).toFixed(1);
      const rainD = Number(
        wm.estimated_rain_days_in_trip ?? wm.expected_rain_days_in_trip ?? 0
      ).toFixed(1);
      const hasSea = wm.sea_water_temp_c !== null && wm.sea_water_temp_c !== undefined;
      const seaC = hasSea ? Math.round(Number(wm.sea_water_temp_c)) : 0;
      const seaSpan = hasSea
        ? `<span class="stub-weather-datum" data-weather-sea="${seaC}">🌊 <span class="num" dir="ltr">${seaC}°C</span></span>`
        : '';
      const tipIdWeather = `weather-tip-${tipKey}`;
      const weatherTooltipHtml = renderWeatherTooltipHtml(
        tipIdWeather,
        wm,
        cityTitle,
        wssVal,
        isHe,
        isWorkplaceCard,
        climatePres
      );
      const weatherDescText = pickWeatherShortDescriptor(wm, isHe);
      const weatherScorePillHtml =
        climatePres.mode === 'STYLE_MISMATCH'
          ? `
                    <span class="stub-weather-score-mismatch">
                      <span aria-hidden="true">⚠️</span>
                      <span>${escapeHtml(climatePres.label)}</span>
                    </span>`
          : `
                    <span class="${wssVal >= 75 ? 'stub-weather-score stub-weather-score-high' : 'stub-weather-score'}">
                      <span>${escapeHtml(weatherDescText)}</span>
                    </span>`;
      const weatherDataAttr =
        climatePres.mode === 'STYLE_MISMATCH'
          ? 'data-weather-status="STYLE_MISMATCH"'
          : `data-weather-status="SCORE" data-weather-score="${wssVal.toFixed(0)}"`;
      const weatherInfoTriggerHtml = renderKpiInfoTriggerHtml(
        tipIdWeather,
        isHe ? 'מידע על מזג האוויר' : 'Weather details'
      );
      stubWeatherHtml = `
                <div class="stub-weather-card" data-weather-compact="true" ${weatherDataAttr} tabindex="0" aria-describedby="${tipIdWeather}">
                  <div class="stub-weather-main">
                    <span class="stub-weather-temp">
                      <span aria-hidden="true">${wIcon}</span>
                      <strong class="num" dir="ltr">${highC}°/${lowC}°C</strong>
                    </span>
                    <span class="stub-weather-main-end">${weatherScorePillHtml}${weatherInfoTriggerHtml}</span>
                  </div>
                  <div class="stub-weather-meta">
                    <span class="stub-weather-datum">☀️ <span class="num" dir="ltr">${sunH}h</span></span>
                    <span class="stub-weather-datum">🌧️ <span class="num" dir="ltr">${rainD}</span> ${isHe ? 'ימי גשם' : 'rain d'}</span>
                    ${seaSpan}
                  </div>
                  ${weatherTooltipHtml}
                </div>`;
    }

    const paxInfo = buildHouseholdPassengerSummary(cardProfile, it, isHe);
    const seatedCount = paxInfo.seatedCount;

    const tierCode = p.recommendation_tier || (idx === 0 ? 'RECOMMENDED' : idx < 4 ? 'TOP_CHOICE' : 'ALTERNATIVE');
    const fbvsVal = p.flight_bonus_value_score ?? p.family_bonus_value_score ?? 0;
    const hasVal = Number(p.holiday_alignment_score ?? 0).toFixed(1);
    const schoolMissed = ow.isOneWay ? 0 : Number(p.total_school_days_missed_across_children || 0);

    let isZeroWorkday = false;
    let effRatioDisplay = '';
    let pairedVacationAttr = '';
    let factCellsHtml = '';
    let oneWayFactCellsHtml = '';
    const pointsCellHtml = renderProposalPointsCellHtml(it, tipKey, isHe);

    if (ow.isOneWay) {
      const flightDateContextText = formatOneWayFlightDateContext(ow.flightDateIso, p, isHe);
      oneWayFactCellsHtml = `
                  <div class="oneway-fact-cell" data-oneway-fact="flight-date">
                    <span class="oneway-fact-label">🗓️ ${isHe ? 'מועד הטיסה' : 'Flight Date'}</span>
                    <strong class="oneway-fact-val">${escapeHtml(flightDateContextText)}</strong>
                  </div>
                  <div class="oneway-fact-cell" data-oneway-fact="trip-length">
                    <span class="oneway-fact-label">🔀 ${isHe ? 'אורך החופשה' : 'Trip Length'}</span>
                    <strong class="oneway-fact-val is-muted">
                      <span class="ow-copy-wide">${escapeHtml(isHe ? 'גמיש — לבחירתך בכיוון השני' : 'Flexible — your choice')}</span>
                      <span class="ow-copy-narrow">${escapeHtml(isHe ? 'גמיש — לבחירתך' : 'Flexible — your choice')}</span>
                    </strong>
                  </div>${pointsCellHtml}`;
    } else {
      const wpFallback =
        p &&
        p.workplace_vacation_days_cost !== undefined &&
        p.workplace_vacation_days_cost !== null
          ? {
              workplace_vacation_days_cost: Number(p.workplace_vacation_days_cost),
              regular_workdays_count: Number(p.regular_workdays_count ?? 0),
              chol_hamoed_workdays_count: Number(p.chol_hamoed_workdays_count ?? 0),
              official_holiday_workdays_saved_count: Number(
                p.official_holiday_workdays_saved_count ?? 0
              ),
              weekend_days_count: Number(p.weekend_days_count ?? 0),
              holiday_or_weekend_days_count: Number(
                p.holiday_or_weekend_days_count ??
                  Number(p.official_holiday_workdays_saved_count ?? 0) +
                    Number(p.weekend_days_count ?? 0)
              )
            }
          : computeTripWorkdaysClient(it.departure_date, it.return_date);
      const wCost = Number(wpFallback.workplace_vacation_days_cost || 0);
      const workdaysStr = Number.isInteger(wCost) ? String(wCost) : wCost.toFixed(1);

      const tripDays =
        p && p.trip_calendar_days !== undefined && p.trip_calendar_days !== null
          ? Math.max(1, Number(p.trip_calendar_days))
          : Math.max(1, diffDaysIso(it.departure_date, it.return_date) + 1);
      const workdaysSaved =
        p && p.workdays_saved_count !== undefined && p.workdays_saved_count !== null
          ? Math.max(0, Math.round(Number(p.workdays_saved_count) * 10) / 10)
          : Math.max(0, Math.round((tripDays - wCost) * 10) / 10);
      isZeroWorkday =
        p && p.is_zero_workday_trip !== undefined && p.is_zero_workday_trip !== null
          ? Boolean(p.is_zero_workday_trip)
          : wCost === 0;
      const effRatioRaw =
        p && p.workday_efficiency_ratio !== undefined && p.workday_efficiency_ratio !== null
          ? Number(p.workday_efficiency_ratio)
          : Math.round((tripDays / Math.max(0.5, wCost)) * 100) / 100;
      effRatioDisplay = effRatioRaw.toFixed(1);
      const effRatioAttr = effRatioRaw.toFixed(2);
      const savedStr = Number.isInteger(workdaysSaved)
        ? String(workdaysSaved)
        : workdaysSaved.toFixed(1);

      const leverageInfo = {
        isWorkplaceCard,
        tripDays,
        workdaysSaved,
        effRatioDisplay,
        isZeroWorkday,
        savedStr
      };

      const missedParenCls =
        schoolMissed === 0 ? 'kpi-missed-paren kpi-missed-zero' : 'kpi-missed-paren';

      const kpiInfo = buildKpiExplanations(
        p,
        it,
        dirInfo,
        seatedCount,
        hasVal,
        schoolMissed,
        fbvsVal,
        wpFallback,
        isHe,
        leverageInfo
      );
      const tipIdWork = `kpi-tip-work-${tipKey}`;
      const workdaysTooltipHtml = renderKpiTooltipHtml(
        tipIdWork,
        kpiInfo.workdaysCost.title,
        kpiInfo.workdaysCost.calc,
        kpiInfo.workdaysCost.meaning,
        isHe
      );
      const workUnitTxt = isHe
        ? (wCost === 1 ? 'יום חופש' : 'ימי חופש')
        : (wCost === 1 ? 'day' : 'days');
      const effPillCls = isZeroWorkday
        ? 'kpi-efficiency-pill kpi-efficiency-pill-zero'
        : 'kpi-efficiency-pill';
      const effPillText = isZeroWorkday
        ? (isHe ? '✨ 0 ימי חופש' : '✨ 0 Workdays')
        : `×${effRatioDisplay}`;
      const effPillHtml = isWorkplaceCard
        ? `<span class="${effPillCls}" data-kpi-efficiency="true" data-workday-ratio="${escapeHtml(effRatioAttr)}"${isZeroWorkday ? '' : ' dir="ltr"'}>${escapeHtml(effPillText)}</span>`
        : '';
      const savedParenCls =
        workdaysSaved > 0 ? 'kpi-saved-paren kpi-saved-positive' : 'kpi-saved-paren';
      const savedParenText =
        workdaysSaved > 0
          ? (isHe
              ? (workdaysSaved === 1 ? 'נחסך יום 1' : `נחסכו ${savedStr} ימים`)
              : `${savedStr} saved`)
          : (isHe ? '0 נחסכו' : '0 saved');
      const savedParenHtml = isWorkplaceCard
        ? ` <span class="${savedParenCls}" data-workdays-saved="${escapeHtml(savedStr)}">(${escapeHtml(savedParenText)})</span>`
        : '';
      const workInfoTriggerHtml = renderKpiInfoTriggerHtml(
        tipIdWork,
        isHe ? 'מידע על חופשת עבודה' : 'Workdays breakdown'
      );
      const workHeadEndHtml = effPillHtml
        ? `<span class="kpi-cell-head-end">${effPillHtml}${workInfoTriggerHtml}</span>`
        : workInfoTriggerHtml;
      const workdaysCellHtml = `
                  <div class="score-pill kpi-cell" data-kpi="workdays-cost" data-workdays="${escapeHtml(workdaysStr)}" tabindex="0" aria-describedby="${tipIdWork}">
                    <div class="kpi-cell-head">
                      <span class="kpi-cell-label">💼 ${isHe ? 'חופשת עבודה' : 'Workdays Off'}</span>
                      ${workHeadEndHtml}
                    </div>
                    <strong class="kpi-cell-val"><span class="num" dir="ltr">${escapeHtml(workdaysStr)}</span> <span class="kpi-workdays-unit">${escapeHtml(workUnitTxt)}</span>${savedParenHtml}</strong>
                    ${workdaysTooltipHtml}
                  </div>`;
      pairedVacationAttr = hasChildrenInSearch ? ' data-paired-vacation="true"' : '';
      factCellsHtml = workdaysCellHtml;
      if (hasChildrenInSearch) {
        const tipIdFit = `kpi-tip-fit-${tipKey}`;
        const schoolFitTooltipHtml = renderKpiTooltipHtml(
          tipIdFit,
          kpiInfo.schoolFit.title,
          kpiInfo.schoolFit.calc,
          kpiInfo.schoolFit.meaning,
          isHe
        );
        const schoolFrontText = isHe
          ? (schoolMissed === 0
              ? '0 חיסורים מבי״ס'
              : schoolMissed === 1
                ? 'יום חיסור 1 מבי״ס'
                : `${schoolMissed} ימי חיסור מבי״ס`)
          : (schoolMissed === 0
              ? '0 school days missed'
              : schoolMissed === 1
                ? '1 school day missed'
                : `${schoolMissed} school days missed`);
        const schoolInfoTriggerHtml = renderKpiInfoTriggerHtml(
          tipIdFit,
          isHe ? 'מידע על התאמה לחופשת בי״ס' : 'School break breakdown'
        );
        factCellsHtml += `
                  <div class="score-pill kpi-cell" data-kpi="school-fit" data-school-missed="${schoolMissed}" tabindex="0" aria-describedby="${tipIdFit}">
                    <div class="kpi-cell-head">
                      <span class="kpi-cell-label">🏫 ${isHe ? 'התאמה לחופשת בי״ס' : 'School Break Fit'}</span>
                      ${schoolInfoTriggerHtml}
                    </div>
                    <strong class="kpi-cell-val"><span class="${missedParenCls}">${escapeHtml(schoolFrontText)}</span></strong>
                    ${schoolFitTooltipHtml}
                  </div>`;
      }
      if (pointsCellHtml) {
        factCellsHtml += pointsCellHtml;
      }
    }

    const strategyCode = String(it.fulfillment_strategy || 'FULL_BONUS_SAME_CABIN');
    const effectiveBookable = options.isBookable !== false && dirInfo.coverage !== 'NONE';
    const cardDefaultDir = ow.isOutboundOnly ? 'outbound' : (ow.isInboundOnly ? 'inbound' : null);
    const elalBookUrl = effectiveBookable
      ? resolveElAlDirectionalBookingUrl(it, cardDefaultDir, false)
      : null;
    const outLeg = (it.outbound_legs && it.outbound_legs[0]) || null;
    const inLeg = (it.inbound_legs && it.inbound_legs[0]) || null;
    const outHasBonus = Boolean(dirInfo.outbound && dirInfo.outbound.hasBonus);
    const inHasBonus = Boolean(dirInfo.inbound && dirInfo.inbound.hasBonus);
    const outSeatChipHtml = renderRouteSeatChipHtml('outbound', dirInfo.outbound, isHe);
    const inSeatChipHtml = renderRouteSeatChipHtml('inbound', dirInfo.inbound, isHe);

    /* Layout: a mouse desktop gets the flight line under each date; a wide touch screen gets that line only
       where the direction has no bonus on round-trips and keeps flight numbers in the drawer; a narrow
       screen gets no line. Both wide layouts get the facts strip. */
    const deskCompact = isDeskCompactLayout();
    const factsStrip = deskCompact || isWideCardLayout();
    const layoutClass = `${deskCompact ? ' is-desk-compact' : ''}${factsStrip ? ' has-facts-strip' : ''}`;
    const outRouteFlightHtml = ow.isInboundOnly
      ? ''
      : deskCompact
        ? renderRouteFlightLineHtml(outLeg, outHasBonus, isHe)
        : (!ow.isOneWay && factsStrip && !outHasBonus ? renderRouteFlightLineHtml(outLeg, false, isHe) : '');
    const inRouteFlightHtml = ow.isOutboundOnly
      ? ''
      : deskCompact
        ? renderRouteFlightLineHtml(inLeg, inHasBonus, isHe)
        : (!ow.isOneWay && factsStrip && !inHasBonus ? renderRouteFlightLineHtml(inLeg, false, isHe) : '');

    const isOpenJawCard = Boolean(
      !ow.isOneWay &&
        it.return_origin_iata &&
        it.destination_iata &&
        String(it.return_origin_iata).trim().toUpperCase() !==
          String(it.destination_iata).trim().toUpperCase()
    );
    const outboundBookUrl =
      effectiveBookable && isOpenJawCard
        ? resolveElAlDirectionalBookingUrl(it, 'outbound', false)
        : elalBookUrl;
    const inboundBookUrl =
      effectiveBookable && isOpenJawCard
        ? resolveElAlDirectionalBookingUrl(it, 'inbound', false)
        : null;
    const originCodeUpper = String(it.origin_iata || 'TLV').trim().toUpperCase();
    const destCodeUpper = cardDestCodeUpper;
    const retOrigCodeUpper = cardRetOrigCodeUpper;
    const originCityShort = resolveLocalizedCityShortName(originCodeUpper, 'תל אביב', 'Tel Aviv', isHe);
    const destCityShort = isDegradedOpenJawInbound
      ? resolveLocalizedCityShortName(effectiveOwDestCode, cityTitle, cityTitle, isHe)
      : resolveLocalizedCityShortName(
          destCodeUpper,
          it.destination_city_he || cityTitle,
          it.destination_city_en || it.destination_city || cityTitle,
          isHe
        );
    const retOrigCityShort = isOpenJawCard
      ? resolveLocalizedCityShortName(retOrigCodeUpper, '', '', isHe)
      : destCityShort;
    const openJawLegLabels = isOpenJawCard
      ? resolveOpenJawLegLabels(
          destCodeUpper,
          retOrigCodeUpper,
          it.destination_city_he || cityTitle,
          it.destination_city_en || it.destination_city || cityTitle,
          isHe
        )
      : { destLabel: destCityShort, retLabel: retOrigCityShort };
    const destLegLabel = openJawLegLabels.destLabel;
    const retLegLabel = openJawLegLabels.retLabel;
    const destEndpointLabel =
      isOpenJawCard && retOrigCityShort && retOrigCityShort !== destCityShort
        ? `${destLegLabel} / ${retLegLabel}`
        : destCityShort;
    const depRouteDateHtml = renderCardRouteDateHtml(it.departure_date, isHe);
    const retRouteDateHtml = renderCardRouteDateHtml(it.return_date, isHe);

    const elalBookBtnHtml =
      effectiveBookable && isOpenJawCard && outboundBookUrl && inboundBookUrl
        ? `
              <div class="btn-elal-book-pair" data-open-jaw-actions="true">
                <a class="btn-elal-book btn-elal-book-leg btn-elal-book-outbound" href="${escapeHtml(outboundBookUrl)}" target="_blank" rel="noopener noreferrer" data-elal-book-link="true" data-elal-book-direction="outbound" data-proposal-idx="${idx}"${keyAttr} title="${escapeHtml(isHe ? `המשך להזמנת טיסת הלוך (${originCityShort} → ${destLegLabel})` : `Continue to outbound booking (${originCityShort} → ${destLegLabel})`)}">
                  <span>🛫 ${isHe ? 'הלוך' : 'Out'} · ${escapeHtml(destLegLabel)}</span>
                  <span dir="ltr" aria-hidden="true">↗</span>
                </a>
                <a class="btn-elal-book btn-elal-book-leg btn-elal-book-inbound" href="${escapeHtml(inboundBookUrl)}" target="_blank" rel="noopener noreferrer" data-elal-book-link="true" data-elal-book-direction="inbound" data-proposal-idx="${idx}"${keyAttr} title="${escapeHtml(isHe ? `המשך להזמנת טיסת חזור (${retLegLabel} → ${originCityShort})` : `Continue to return booking (${retLegLabel} → ${originCityShort})`)}">
                  <span>🛬 ${isHe ? 'חזור' : 'Ret'} · ${escapeHtml(retLegLabel)}</span>
                  <span dir="ltr" aria-hidden="true">↗</span>
                </a>
              </div>
            `
        : effectiveBookable && elalBookUrl
          ? `
              <a class="btn-elal-book" href="${escapeHtml(elalBookUrl)}" target="_blank" rel="noopener noreferrer" data-elal-book-link="true"${ow.isOneWay ? ` data-elal-book-direction="${ow.isInboundOnly ? 'inbound' : 'outbound'}"` : ''} data-proposal-idx="${idx}"${keyAttr} title="${escapeHtml(ow.isOneWay ? (isHe ? 'פתיחת מדריך ההזמנה לטיסת הכיוון האחד ובדיקת זמינות מושבי הבונוס' : 'Open the one-way booking guide and check bonus seat availability') : (isHe ? 'פתיחת מדריך ההזמנה ובדיקת זמינות מושבי הבונוס' : 'Open the booking guide and check bonus seat availability'))}">
                <span>✈️ ${isHe ? 'המשך להזמנה' : 'Continue to Booking'}</span>
                <span dir="ltr" aria-hidden="true">↗</span>
              </a>
            `
          : '';
    const saveBtnHtml =
      options.showSaveButton === false
        ? ''
        : typeof options.saveButtonHtml === 'string'
          ? options.saveButtonHtml
          : `<button type="button" class="btn-save-favorite${options.isSaved ? ' is-saved' : ''}" data-proposal-idx="${idx}"${keyAttr}${deskCompact ? ` title="${isHe ? 'מועדפים' : 'Favorites'}"` : ''} aria-pressed="${options.isSaved ? 'true' : 'false'}" aria-label="${options.isSaved ? (isHe ? 'הסרת חופשה מהמועדפים' : 'Remove trip from favorites') : (isHe ? 'שמירת חופשה למועדפים' : 'Save trip to favorites')}"><span class="btn-save-favorite-icon" aria-hidden="true">${options.isSaved ? '♥' : '♡'}</span><span class="btn-save-favorite-label">${options.isSaved ? (isHe ? 'שמור' : 'Saved') : (isHe ? 'שמירה' : 'Save')}</span></button>`;
    const sharePlanBtnHtml = `
              <button type="button" class="btn-share-plan" role="menuitem" data-share-plan-trigger="true" data-proposal-idx="${idx}"${keyAttr} aria-haspopup="dialog" aria-controls="share-plan-modal" aria-label="${isHe ? 'שיתוף תוכנית החופשה במייל או בוואטסאפ' : 'Share vacation plan via Email or WhatsApp'}">
                <span class="btn-share-plan-icon" aria-hidden="true">📤</span>
                <span class="btn-share-plan-label">${isHe ? 'שתף בוואטסאפ/מייל' : 'Share via WhatsApp/Email'}</span>
              </button>
            `;
    const bookingGuideBtnHtml =
      effectiveBookable && elalBookUrl
        ? `
              <button type="button" class="btn-booking-guide" role="menuitem" data-booking-guide-trigger="true" data-proposal-idx="${idx}"${keyAttr} aria-haspopup="dialog" aria-controls="booking-handoff-modal" aria-label="${isHe ? 'פתיחת מדריך ההזמנה באל על' : 'Open EL AL booking guide'}">
                <span class="btn-booking-guide-icon" aria-hidden="true">📖</span>
                <span class="btn-booking-guide-label">${isHe ? 'מדריך הזמנה באל על' : 'EL AL Booking Guide'}</span>
              </button>
            `
        : '';
    const moreMenuId = `card-more-menu-${tipKey}`;
    const cardMoreWrapHtml = `
              <div class="card-more-wrap">
                <button type="button" class="btn-card-more" aria-haspopup="menu" aria-expanded="false" aria-controls="${escapeHtml(moreMenuId)}"${deskCompact ? ` title="${isHe ? 'עוד פעולות' : 'More actions'}"` : ''}>
                  <span aria-hidden="true">⋯</span>
                  <span class="btn-card-more-label">${isHe ? 'עוד' : 'More'}</span>
                </button>
                <div class="card-more-menu" id="${escapeHtml(moreMenuId)}" role="menu" hidden>
                  ${sharePlanBtnHtml}
                  ${bookingGuideBtnHtml}
                </div>
              </div>
            `;
    const secondaryActionsHtml = `
              <div class="proposal-secondary-actions">
                ${saveBtnHtml}
                ${cardMoreWrapHtml}
              </div>
            `;

    const tipIdCtos = `ctos-tip-${tipKey}`;
    const ctosRawVal = Number(p.combined_trip_optimization_score || 0);
    const ctosStr = ctosRawVal.toFixed(1);
    const rating = computeProposalRating10(ctosRawVal, isHe);
    const ctosTooltipHtml = renderCtosTooltipHtml(
      tipIdCtos,
      p,
      Number(p.holiday_alignment_score ?? 0),
      Number(fbvsVal || 0),
      climatePres,
      isWorkplaceCard,
      isHe
    );
    const detailsDrawerId = `bf-details-drawer-${tipKey}`;
    const detailsSectionHtml = renderDetailsDrawerHtml({
      detailsDrawerId,
      outLeg,
      inLeg,
      dirInfo,
      wm,
      climatePres,
      hasChildrenInSearch,
      p,
      cardProfile,
      schoolMissed,
      rating,
      isZeroWorkday,
      effRatioDisplay,
      isHe
    });
    const accentCls = ow.isOneWay
      ? ' is-oneway'
      : dirInfo.coverage === 'BOTH_DIRECTIONS' || tierCode === 'RECOMMENDED'
        ? ' bp-accent-pine'
        : rating.tierKey === 'basic'
          ? ' bp-accent-slate'
          : ' bp-accent-azure';

    const mergedHolidaysRaw =
      !ow.isOneWay && isWorkplaceCard && Array.isArray(p.merged_holidays) && p.merged_holidays.length > 0
        ? p.merged_holidays
        : (!ow.isOneWay && isWorkplaceCard && it.departure_date && it.return_date
            ? detectMergedWorkplaceHolidaysClient(it.departure_date, it.return_date)
            : []);
    const mergedStripHtml =
      !ow.isOneWay && isWorkplaceCard && mergedHolidaysRaw.length > 0
        ? (() => {
            const isMergedCombo = mergedHolidaysRaw.length >= 2;
            const spansYkAbroad = mergedHolidaysRaw.some((m) => Boolean(m.is_stay_abroad_holiday));
            const chipsHtml = mergedHolidaysRaw
              .map((m) => {
                const chipLabel = isHe
                  ? (m.short_name_he || m.name_he || m.code)
                  : (m.short_name_en || m.name_en || m.code);
                return `<span class="merged-holiday-chip" data-holiday-code="${escapeHtml(m.code || '')}">${escapeHtml(chipLabel)}</span>`;
              })
              .join('<span class="merged-holiday-plus" aria-hidden="true">+</span>');
            const prefixTxt = isMergedCombo
              ? (isHe ? '🌉 איחוד חגים:' : '🌉 Merged holidays:')
              : (isHe ? '🗓️ חג משק:' : '🗓️ Workplace holiday:');
            const ykPillHtml = spansYkAbroad
              ? `<span class="merged-yk-pill">${isHe ? '✈️ שהייה בחו״ל בכיפור · חוסך יום חופש' : '✈️ Abroad over Yom Kippur · saves 1 workday'}</span>`
              : '';
            return `
                  <div class="card-merged-holidays-strip ${isMergedCombo ? 'is-mega-combo' : 'is-single-holiday'}" data-merged-holidays="true" data-merged-count="${mergedHolidaysRaw.length}"${spansYkAbroad ? ' data-yom-kippur-abroad="true"' : ''}>
                    <span class="merged-holidays-label">${escapeHtml(prefixTxt)}</span>
                    <span class="merged-holidays-chain">${chipsHtml}</span>
                    ${ykPillHtml}
                  </div>
                `;
          })()
        : '';

    const topBannerHtml = options.topBannerHtml ? String(options.topBannerHtml) : '';
    const footerExtraHtml = options.footerExtraHtml ? String(options.footerExtraHtml) : '';

    /* Wide: one strip at the bottom of the pass body, behind a tear line, with honest facts.
       Narrow: round-trip facts stay on the stub; one-way facts sit honestly under the route bar with no stub KPI grid. */
    const factsStripHtml = factsStrip
      ? (ow.isOneWay
          ? `
                <div class="pass-facts-strip is-oneway-strip" data-oneway-facts="true">${oneWayFactCellsHtml}
                </div>`
          : `
                <div class="pass-facts-strip"${pairedVacationAttr}>${factCellsHtml}
                </div>`)
      : '';
    const narrowPointsHtml = !factsStrip
      ? (ow.isOneWay
          ? `
                <div class="oneway-narrow-facts" data-oneway-facts="true">
                  <div class="oneway-narrow-facts-grid">${oneWayFactCellsHtml}
                  </div>
                </div>`
          : '')
      : '';

    const outboundEndpointHtml = ow.isInboundOnly
      ? renderMissingLegHtml(originCityShort, 'outbound', ow.missingAlertDirection, idx, keyAttr, isHe)
      : `
                    <span class="route-city">${escapeHtml(originCityShort)}</span>
                    <span class="route-date-line">
                      ${depRouteDateHtml}
                      ${outSeatChipHtml}
                    </span>
                    ${outRouteFlightHtml}`;

    const inboundEndpointHtml = ow.isOutboundOnly
      ? renderMissingLegHtml(destEndpointLabel, 'inbound', ow.missingAlertDirection, idx, keyAttr, isHe)
      : `
                    <span class="route-city">${escapeHtml(destEndpointLabel)}</span>
                    <span class="route-date-line">
                      ${retRouteDateHtml}
                      ${inSeatChipHtml}
                    </span>
                    ${inRouteFlightHtml}`;

    let routeArcHtml = '';
    if (ow.isOneWay) {
      const pillWide = ow.isInboundOnly
        ? (isHe ? 'כיוון אחד · חזור' : 'One-way · Return')
        : (isHe ? 'כיוון אחד · הלוך' : 'One-way · Outbound');
      const pillNarrow = ow.isInboundOnly
        ? (isHe ? 'חזור בלבד' : 'Return only')
        : (isHe ? 'הלוך בלבד' : 'Outbound only');
      const startDotCls = ow.isInboundOnly ? 'route-arc-dot is-hollow' : 'route-arc-dot is-filled';
      const endDotCls = ow.isInboundOnly ? 'route-arc-dot is-filled' : 'route-arc-dot is-hollow';
      const startSegCls = ow.isInboundOnly ? 'route-arc-seg is-faded' : 'route-arc-seg is-solid-bonus';
      const endSegCls = ow.isInboundOnly ? 'route-arc-seg is-solid-bonus' : 'route-arc-seg is-faded';
      const arcDirCls = ow.isInboundOnly ? 'is-dir-inbound' : 'is-dir-outbound';
      const arrowChar = (isHe !== ow.isInboundOnly) ? '←' : '→';
      const arcDirData = ow.isInboundOnly ? 'inbound' : 'outbound';
      routeArcHtml = `
                  <div class="route-arc-Track">
                    <span class="route-nights-pill is-oneway" data-oneway-pill="${arcDirData}">
                      <span class="ow-copy-wide">${escapeHtml(pillWide)}</span>
                      <span class="ow-copy-narrow">${escapeHtml(pillNarrow)}</span>
                    </span>
                    <div class="route-arc-line is-oneway" data-oneway-arc="${arcDirData}">
                      <span class="${startDotCls}" aria-hidden="true"></span>
                      <span class="${startSegCls}" aria-hidden="true"></span>
                      <span class="route-arc-direction ${arcDirCls}" data-arc-direction="${arcDirData}" aria-hidden="true">
                        <span class="route-arc-plane">✈️</span>
                        <span class="route-arc-arrow">${arrowChar}</span>
                      </span>
                      <span class="${endSegCls}" aria-hidden="true"></span>
                      <span class="${endDotCls}" aria-hidden="true"></span>
                    </div>
                  </div>`;
    } else {
      routeArcHtml = `
                  <div class="route-arc-Track">
                    <span class="route-nights-pill" dir="auto">${escapeHtml(formatNightsLabel(it.trip_nights, isHe))}</span>
                    <div class="route-arc-line">
                      <span>●</span>
                      <span class="route-arc-dash"></span>
                      <span class="route-arc-plane" aria-hidden="true">✈️</span>
                      <span class="route-arc-dash"></span>
                      <span>●</span>
                    </div>
                  </div>`;
    }

    const oneWayArticleAttrs = ow.isOneWay
      ? ` data-oneway="true" data-oneway-direction="${escapeHtml(ow.oneWayDir)}"`
      : '';
    const showAwardHelpStrip = Boolean(
      state.lastOutboundBookingProposalId &&
        propId &&
        String(propId) === String(state.lastOutboundBookingProposalId)
    );
    const awardHelpStripHtml = showAwardHelpStrip
      ? renderAwardHelpStripHtml(propId, isHe, Boolean(state.awardHelpStripOpen), idx, proposalKey)
      : '';
    const rawCabinCode = String(it.primary_cabin || '').trim().toUpperCase();
    const cabinChipHtml =
      rawCabinCode === 'ECONOMY' || rawCabinCode === 'PREMIUM' || rawCabinCode === 'BUSINESS'
        ? `<span class="card-cabin-chip" data-cabin="${rawCabinCode}">${escapeHtml(formatHandoffCabinLabel(rawCabinCode, isHe))}</span>`
        : '';
    const rawDemandTier = String((p.demand_heat && p.demand_heat.tier) || '').trim().toUpperCase();
    const demandTierAttr = rawDemandTier ? ` data-demand-tier="${escapeHtml(rawDemandTier)}"` : '';
    const demandChipHtml =
      rawDemandTier === 'HOT'
        ? (() => {
            const label = isHe ? '🔥 ביקוש גבוה' : '🔥 High demand';
            const tip = isHe
              ? 'יעד ותקופה בביקוש שיא באתר — מושבי הבונוס כאן נחטפים מהר ועשויים להיתפס בין הסנכרונים היומיים'
              : 'Very popular destination and dates on the site — bonus seats here go fast between daily syncs';
            return `<span class="card-demand-chip" data-demand-tier="HOT" title="${escapeHtml(tip)}" aria-label="${escapeHtml(tip)}">${escapeHtml(label)}</span>`;
          })()
        : '';

    return `
          <article class="proposal-card tier-${escapeHtml(tierCode)}${accentCls}${extraClass}${layoutClass}" data-strategy="${escapeHtml(strategyCode)}" data-bonus-directions="${escapeHtml(dirInfo.dirAttr)}" data-destination-iata="${escapeHtml(destCodeUpper)}" data-return-origin-iata="${escapeHtml(retOrigCodeUpper)}" data-rating-tier="${escapeHtml(rating.tierKey)}" data-proposal-idx="${idx}"${keyAttr}${propIdAttr}${oneWayArticleAttrs}${demandTierAttr}>
            <div class="proposal-pass-grid">
              <div class="proposal-pass-main">
                <div class="proposal-top-bar">
                  <div class="proposal-dest-header">
                    <span class="proposal-dest-icon" aria-hidden="true">${destIcon}</span>
                    <div class="proposal-title-group">
                      <strong class="proposal-dest-title">${escapeHtml(cityTitle)}</strong>
                      ${cabinChipHtml}
                      ${demandChipHtml}
                      ${topStyleChipHtml}
                    </div>
                  </div>
                  ${deskCompact ? secondaryActionsHtml : ''}
                </div>

                <div class="boarding-route-bar">
                  <div class="route-endpoint">
                    ${outboundEndpointHtml}
                  </div>
                  ${routeArcHtml}
                  <div class="route-endpoint route-endpoint-end">
                    ${inboundEndpointHtml}
                  </div>
                  ${mergedStripHtml}
                </div>

                ${narrowPointsHtml}
                ${factsStripHtml}
                ${deskCompact ? '' : detailsSectionHtml}
                ${topBannerHtml}
              </div>

              <div class="proposal-pass-stub">
                ${
                  options && options.hideScore === true
                    ? ''
                    : ow.isOneWay
                      ? `<div class="stub-score-header">
                  <div
                    class="stub-oneway-status-pill"
                    data-oneway-status="${escapeHtml(ow.isInboundOnly ? 'missing-outbound' : 'missing-return')}"
                    data-oneway-direction="${escapeHtml(ow.oneWayDir || '')}"
                  >
                    <span class="stub-oneway-status-icon" aria-hidden="true">${ow.isInboundOnly ? '🛬' : '🛫'}</span>
                    <span class="stub-oneway-status-text">
                      <strong class="stub-oneway-status-title">${escapeHtml(isHe ? 'בונוס בכיוון אחד' : 'One-way bonus')}</strong>
                      <span class="stub-oneway-status-sub">${escapeHtml(
                        ow.isInboundOnly
                          ? (isHe ? 'ללא הלוך' : 'No outbound')
                          : (isHe ? 'ללא חזור' : 'No return')
                      )}</span>
                    </span>
                  </div>
                </div>`
                      : `<div class="stub-score-header">
                  <div
                    class="stub-ctos-badge rating-tier-${escapeHtml(rating.tierCss)}"
                    role="button"
                    tabindex="0"
                    aria-expanded="false"
                    aria-describedby="${escapeHtml(tipIdCtos)}"
                    data-rating-10="${escapeHtml(rating.score10Str)}"
                    data-ctos-raw="${escapeHtml(ctosStr)}"
                    data-rating-tier="${escapeHtml(rating.tierKey)}"
                  >
                    <span class="stub-ctos-score-val" dir="ltr">${escapeHtml(rating.score10Str)}</span>
                    <span class="stub-ctos-text">
                      <strong class="stub-ctos-word">${escapeHtml(rating.word)}</strong>
                      <span class="stub-ctos-sub">${escapeHtml(rating.subtitle)}</span>
                    </span>
                    <span class="stub-ctos-info-hint kpi-info-trigger" data-tooltip-trigger="true" aria-hidden="true">ⓘ</span>
                    ${ctosTooltipHtml}
                  </div>
                </div>`
                }
                ${stubWeatherHtml}

                ${factsStrip || ow.isOneWay ? '' : `<div class="stub-kpi-grid"${pairedVacationAttr}>${factCellsHtml}
                </div>`}

                <div class="stub-actions-stack">
                  ${elalBookBtnHtml}
                  ${deskCompact ? '' : secondaryActionsHtml}
                </div>
              </div>
            </div>
            ${awardHelpStripHtml}
            ${footerExtraHtml}
          </article>
        `;
  }

  function buildPreSearchShowcaseHtml(isHe) {
    const selectHolidayEl = document.getElementById('select-direct-holiday');
    const holidayOpts = selectHolidayEl
      ? Array.from(selectHolidayEl.options || []).filter((o) => o && o.value)
      : [];
    const optByCode = (code) => holidayOpts.find((o) => String(o.value).toUpperCase() === code) || null;
    const cleanOptLabel = (opt, fallbackHe, fallbackEn) => {
      if (!opt) return isHe ? fallbackHe : fallbackEn;
      const raw = String(opt.textContent || '').trim();
      const short = raw.split('—')[0].split('(')[0].trim();
      return short || (isHe ? fallbackHe : fallbackEn);
    };

    const bestYearOpt = optByCode('BEST_YEAR_MAXIMIZER');
    const primaryHolidayOpt = bestYearOpt || holidayOpts[0] || null;
    const primaryHolidayCode = bestYearOpt ? 'BEST_YEAR_MAXIMIZER' : (primaryHolidayOpt ? String(primaryHolidayOpt.value) : 'PESACH');
    const primaryHolidayYear =
      primaryHolidayOpt && primaryHolidayOpt.dataset && primaryHolidayOpt.dataset.year
        ? String(primaryHolidayOpt.dataset.year)
        : '';
    const primaryPresetTitle = isHe
      ? '✨ הכי משתלמת בשנה הקרובה'
      : '✨ Best value vacation this year';
    const primaryPresetHint = isHe
      ? 'חגים וגשרים מדורגים אוטומטית עם מושבי בונוס'
      : 'Auto-ranked bridges & holidays with bonus seats';

    const weekendPresetTitle = isHe ? '🗓️ סופ״שים קרובים' : '🗓️ Upcoming weekends';
    const weekendPresetHint = isHe
      ? 'גיחות חמישי–שבת (או ±1 יום) עם בונוס זמין'
      : 'Thu–Sat getaways (or ±1 day) with open bonus seats';

    const eyebrow = isHe ? '✈️ ברוכים הבאים ל־BonusFlights' : '✈️ Welcome to BonusFlights';
    const headline = isHe ? 'לאן טסים בחופשה הבאה?' : 'Where to for your next getaway?';
    const subtitle = isHe
      ? 'בחרו חופשה בטופס או התחילו בלחיצה אחת כדי לראות איפה יש מושבי בונוס זמינים באל על.'
      : 'Pick a vacation in the search form or start in one click to see live EL AL bonus seat availability.';
    const ctaLabel = isHe ? '✈️ מצא לי חופשות' : '✈️ Find My Vacations';
    const quickHeading = isHe ? 'או התחילו מהר בלחיצה אחת:' : 'Or jump right in:';
    const flexDatesTitle = isHe ? '📅 טווח תאריכים גמיש' : '📅 Flexible date range';
    const flexDatesHint = isHe
      ? 'בחרו חודשים ומשך טיול ונאתר כל תאריך פנוי'
      : 'Pick months and trip length to scan every open date';

    const tuesdayStampHtml = buildPresearchTuesdayStampHtml(isHe);

    return `
      <div
        class="awaiting-flights-showcase presearch-departure-showcase"
        id="presearch-departure-showcase"
        data-showcase-mode="presearch"
        role="region"
        aria-label="${escapeHtml(headline)}"
      >
        ${tuesdayStampHtml}
        <div class="awaiting-flights-scrim presearch-departure-scrim">
          <div class="awaiting-flights-badges">
            <span class="awaiting-flights-pill">${escapeHtml(eyebrow)}</span>
          </div>
          <h3 class="awaiting-flights-headline presearch-departure-headline">${escapeHtml(headline)}</h3>
          <p class="awaiting-flights-sub presearch-departure-sub">${escapeHtml(subtitle)}</p>

          <div class="presearch-cta-row">
            <button type="button" class="btn-primary btn-presearch-primary" id="btn-presearch-run-now">
              ${escapeHtml(ctaLabel)}
            </button>
          </div>

          <div class="presearch-presets-wrap">
            <span class="presearch-presets-kicker">${escapeHtml(quickHeading)}</span>
            <div class="presearch-presets-grid">
              <button
                type="button"
                class="presearch-preset-btn"
                data-presearch-preset="holiday_primary"
                data-preset-holiday="${escapeHtml(primaryHolidayCode)}"
                data-preset-year="${escapeHtml(primaryHolidayYear)}"
              >
                <span class="presearch-preset-title">${escapeHtml(primaryPresetTitle)}</span>
                <span class="presearch-preset-hint">${escapeHtml(primaryPresetHint)}</span>
              </button>
              <button
                type="button"
                class="presearch-preset-btn"
                data-presearch-preset="weekend_getaway"
                data-preset-holiday="WEEKEND_GETAWAY"
              >
                <span class="presearch-preset-title">${escapeHtml(weekendPresetTitle)}</span>
                <span class="presearch-preset-hint">${escapeHtml(weekendPresetHint)}</span>
              </button>
              <button
                type="button"
                class="presearch-preset-btn"
                data-presearch-preset="flexible_range"
              >
                <span class="presearch-preset-title">${escapeHtml(flexDatesTitle)}</span>
                <span class="presearch-preset-hint">${escapeHtml(flexDatesHint)}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    `;
  }

  function renderFlycardUndoBanner() {
    const el = document.getElementById('flycard-undo-banner');
    if (!el) return;
    const isHe = state.locale === 'he';
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    if (!isAuthed || !state.flycardUndoState) {
      el.innerHTML = '';
      el.setAttribute('hidden', '');
      el.style.display = 'none';
      return;
    }
    const msg = isHe
      ? '✓ תעריף FLY CARD הופעל בחשבונך.'
      : '✓ FLY CARD rates activated on your account.';
    const undoLabel = isHe ? 'מעדיף תעריף רגיל? החזר' : 'Prefer regular rates? Undo';
    const dismissAria = isHe ? 'סגור הודעה' : 'Dismiss notice';
    el.innerHTML = `
      <span class="flycard-undo-msg">${escapeHtml(msg)}</span>
      <div class="flycard-undo-actions">
        <button type="button" class="btn-flycard-undo" id="btn-undo-flycard-activation">${escapeHtml(undoLabel)}</button>
        <button type="button" class="btn-flycard-undo-dismiss" id="btn-dismiss-flycard-undo" aria-label="${escapeHtml(dismissAria)}">✕</button>
      </div>
    `;
    el.removeAttribute('hidden');
    el.style.display = 'flex';
  }

  function renderGuestPersonalizeBanner() {
    const el = document.getElementById('guest-personalize-banner');
    if (!el) return;
    const isHe = state.locale === 'he';
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    const hasResults =
      state.hasExecutedSearch &&
      !state.validationErrorHe &&
      !state.validationErrorEn &&
      getRenderableBonusProposals(state.proposals).length > 0;
    if (isAuthed || !hasResults || state.guestPersonalizeBannerDismissed) {
      el.innerHTML = '';
      el.setAttribute('hidden', '');
      el.style.display = 'none';
      return;
    }
    const leadTxt = isHe
      ? 'התאם את התוצאות אליך —'
      : 'Personalize your results —';
    const bodyTxt = isHe
      ? 'התחברות עם Google שומרת את הרכב הנוסעים, מסננת לפי יתרת הנקודות שלך, מתאימה תעריף למחזיקי FLY CARD ומאפשרת לשמור מועדפים והתראות.'
      : 'sign in with Google to save travelers, filter by points balance, match FLY CARD rates, and save favorites and alerts.';
    const ctaTxt = isHe ? 'כניסה עם Google' : 'Sign in with Google';
    const dismissAria = isHe ? 'סגור הצעה' : 'Dismiss suggestion';
    el.innerHTML = `
      <p class="guest-personalize-copy">
        <strong class="guest-personalize-lead">${escapeHtml(leadTxt)}</strong>
        <span>${escapeHtml(bodyTxt)}</span>
      </p>
      <div class="guest-personalize-actions">
        <button type="button" class="btn-guest-personalize-signin" id="btn-guest-personalize-signin">
          <svg class="google-mark-svg" viewBox="0 0 18 18" width="14" height="14" aria-hidden="true">
            <path fill="#4285F4" d="M17.64 9.2c0-.64-.06-1.25-.16-1.84H9v3.48h4.84a4.14 4.14 0 0 1-1.8 2.72v2.26h2.92c1.7-1.57 2.68-3.88 2.68-6.62z"></path>
            <path fill="#34A853" d="M9 18c2.43 0 4.47-.8 5.96-2.18l-2.92-2.26c-.8.54-1.84.86-3.04.86-2.34 0-4.32-1.58-5.03-3.71H.96v2.33A9 9 0 0 0 9 18z"></path>
            <path fill="#FBBC05" d="M3.97 10.71A5.41 5.41 0 0 1 3.69 9c0-.59.1-1.17.28-1.71V4.96H.96A9 9 0 0 0 0 9c0 1.45.35 2.82.96 4.04l3.01-2.33z"></path>
            <path fill="#EA4335" d="M9 3.58c1.32 0 2.51.45 3.44 1.35l2.58-2.58C13.46.89 11.43 0 9 0A9 9 0 0 0 .96 4.96l3.01 2.33C4.68 5.16 6.66 3.58 9 3.58z"></path>
          </svg>
          <span>${escapeHtml(ctaTxt)}</span>
        </button>
        <button type="button" class="btn-guest-personalize-dismiss" id="btn-dismiss-guest-personalize" aria-label="${escapeHtml(dismissAria)}">✕</button>
      </div>
    `;
    el.removeAttribute('hidden');
    el.style.display = 'flex';
  }

  function renderPointsBudgetBanner() {
    const el = document.getElementById('points-budget-banner');
    if (!el) return;
    const isHe = state.locale === 'he';
    const isAuthed = Boolean(state.auth && state.auth.authenticated);
    const hasResults =
      state.hasExecutedSearch &&
      !state.validationErrorHe &&
      !state.validationErrorEn &&
      getRenderableBonusProposals(state.proposals).length > 0;
    const bal = isAuthed
      ? Math.max(
          0,
          Math.round(
            Number(
              state.activeMatmidPointsBalance ||
                (state.profile && state.profile.matmid_points_balance) ||
                0
            )
          )
        )
      : 0;
    if (!isAuthed || !hasResults) {
      el.innerHTML = '';
      el.setAttribute('hidden', '');
      el.style.display = 'none';
      return;
    }
    if (state.ignorePointsBudget && bal > 0) {
      const msg = isHe ? '🪙 מציג גם מעל היתרה' : '🪙 Showing over-budget options too';
      const btnLbl = isHe ? 'החזר סינון יתרה' : 'Restore balance filter';
      el.innerHTML = `
        <span class="points-budget-msg">${escapeHtml(msg)}</span>
        <button type="button" class="btn-points-budget-action" id="btn-restore-points-budget">${escapeHtml(btnLbl)}</button>
      `;
      el.setAttribute('data-budget-mode', 'ignored');
      el.removeAttribute('hidden');
      el.style.display = 'flex';
      return;
    }
    const filteredCnt = Math.max(0, Number(state.pointsBudgetFilteredCount || 0));
    if (filteredCnt > 0 && bal > 0) {
      const balFmt = bal.toLocaleString('en-US');
      const msg = isHe
        ? `🪙 ${filteredCnt} הצעות נוספות הוסתרו כי הן מעל יתרת הנקודות שלך (${balFmt} נק׳ לכרטיס בודד).`
        : `🪙 ${filteredCnt} more options hidden above your points balance (${balFmt} pts per ticket).`;
      const showBtnLbl = isHe ? 'הצג גם מעל היתרה' : 'Show over-budget too';
      const unlockCnt = Math.max(0, Number(state.flycardUnlockableCount || 0));
      const hasFc = Boolean(state.activeHasFlycard);
      const unlockHtml =
        !hasFc && unlockCnt > 0
          ? `<div class="points-budget-flycard-hint">
               <span>${
                 isHe
                   ? `עם FLY CARD נמצאו <span class="num" dir="ltr">${unlockCnt}</span> טיסות שנכנסות ביתרה שלך`
                   : `With FLY CARD, <span class="num" dir="ltr">${unlockCnt}</span> flights fit your balance`
               }</span>
               <button type="button" class="btn-points-flycard-unlock" id="btn-enable-flycard-from-empty">${
                 isHe ? 'הפעל תעריף FLY CARD' : 'Switch to FLY CARD'
               }</button>
             </div>`
          : '';
      el.innerHTML = `
        <div class="points-budget-row">
          <span class="points-budget-msg">${escapeHtml(msg)}</span>
          <button type="button" class="btn-points-budget-action" id="btn-show-over-budget">${escapeHtml(showBtnLbl)}</button>
        </div>
        ${unlockHtml}
      `;
      el.setAttribute('data-budget-mode', 'filtered');
      el.removeAttribute('hidden');
      el.style.display = 'flex';
      return;
    }
    el.innerHTML = '';
    el.setAttribute('hidden', '');
    el.style.display = 'none';
  }

  function renderResultsSortBar() {
    const bar = document.getElementById('results-sort-bar');
    if (!bar) return;
    const showBar = Boolean(
      state.hasExecutedSearch &&
        !state.validationErrorHe &&
        !state.validationErrorEn &&
        getRenderableBonusProposals(state.proposals).length > 0
    );
    if (!showBar) {
      bar.setAttribute('hidden', '');
      bar.style.display = 'none';
      return;
    }
    const activeSort = String(state.sortBy || 'RECOMMENDED').toUpperCase();
    bar.querySelectorAll('[data-sort-by]').forEach((btn) => {
      const val = String(btn.getAttribute('data-sort-by') || '').toUpperCase();
      const isAct = val === activeSort;
      btn.classList.toggle('is-active', isAct);
      btn.setAttribute('aria-checked', isAct ? 'true' : 'false');
    });
    bar.removeAttribute('hidden');
    bar.style.display = 'flex';
  }

  function renderProposals() {
    const container = document.getElementById('proposals-container');
    if (!container) return;
    const existingAwardStrip = container.querySelector('details.award-help-strip');
    if (existingAwardStrip) {
      state.awardHelpStripOpen = Boolean(existingAwardStrip.open);
    }
    const isHe = state.locale === 'he';
    const renderableProposals = getRenderableBonusProposals(state.proposals);
    updateZoneResultsTitle();
    renderFlycardUndoBanner();
    renderGuestPersonalizeBanner();
    renderPointsBudgetBanner();
    renderResultsSortBar();
    clearProposalRegistryPrefix('search:');

    if (state.isSearching && state.searchLoadingVisible && state.searchLoadingMode === 'skeleton') {
      container.innerHTML = buildSearchSkeletonsHtml();
      return;
    }

    if (state.validationErrorHe || state.validationErrorEn) {
      const valMsg = isHe
        ? (state.validationErrorHe || 'נא לבדוק את ערכי הקלט בטופס ולנסות שוב.')
        : (state.validationErrorEn || 'Check your search or profile inputs and try again.');
      container.innerHTML = `
        <div class="status-banner-card">
          <strong class="status-banner-title">
            ⚠️ ${isHe ? 'ערכי קלט לא תקינים' : 'Invalid Search or Profile Inputs'}
          </strong>
          <p class="status-banner-body">
            ${escapeHtml(valMsg)}
          </p>
        </div>
      `;
      return;
    }

    if (!state.hasExecutedSearch && renderableProposals.length === 0) {
      state.visibleRenderableProposals = [];
      container.innerHTML = buildPreSearchShowcaseHtml(isHe);
      return;
    }

    if (renderableProposals.length === 0) {
      const NO_SYNCED_FLIGHTS_TOKEN_HE = 'אין משיכה של טיסות מהשרת';
      const rawHe = String(state.statusMessageHe || '');
      const lastQEmpty = state.lastSearchQuery || null;
      const executedDirEmpty = String((lastQEmpty && lastQEmpty.search_direction) || 'ROUND_TRIP')
        .trim()
        .toUpperCase();
      const isOneWayEmpty =
        executedDirEmpty === 'OUTBOUND_ONLY' || executedDirEmpty === 'INBOUND_ONLY';
      const isWpEmpty = isWorkplaceModeProfile(state.profile);
      const hasBudgetActive =
        !isOneWayEmpty &&
        isWpEmpty &&
        state.maxWorkdaysOffBudget !== null &&
        Number.isFinite(state.maxWorkdaysOffBudget);
      const isBudgetEmpty = Boolean(hasBudgetActive && (state.workdaysBudgetExceeded || !rawHe.includes(NO_SYNCED_FLIGHTS_TOKEN_HE)));
      const activeQueryCabins = normalizeSelectedCabins(
        state.lastSearchQuery && state.lastSearchQuery.preferred_cabins
      );
      const isCabinFilteredEmpty = activeQueryCabins.length > 0;
      const cabinFilterLabel = isCabinFilteredEmpty
        ? formatCabinListLabel(activeQueryCabins, isHe)
        : '';
      const isMultiCabinFilter = activeQueryCabins.length > 1;
      const isPointsBudgetEmpty = Boolean(
        state.auth &&
          state.auth.authenticated &&
          Number(state.pointsBudgetFilteredCount || 0) > 0 &&
          !state.ignorePointsBudget
      );
      const isTuesdayRoundTripEmpty = Boolean(
        lastQEmpty &&
          lastQEmpty.allow_one_way_fallback === false &&
          !isOneWayEmpty &&
          !isPointsBudgetEmpty &&
          !isBudgetEmpty
      );
      const pointsFilteredCnt = Math.max(0, Number(state.pointsBudgetFilteredCount || 0));
      const flycardUnlockCnt = Math.max(0, Number(state.flycardUnlockableCount || 0));
      const activePtsBal = Math.max(
        0,
        Math.round(
          Number(
            state.activeMatmidPointsBalance ||
              (state.profile && state.profile.matmid_points_balance) ||
              0
          )
        )
      );
      const activePtsBalFmt = activePtsBal.toLocaleString('en-US');
      const isStandardUnsynced =
        !isPointsBudgetEmpty &&
        !isBudgetEmpty &&
        !isTuesdayRoundTripEmpty &&
        !isCabinFilteredEmpty &&
        !isOneWayEmpty &&
        (!rawHe || rawHe.includes(NO_SYNCED_FLIGHTS_TOKEN_HE));
      const selectDestEl = document.getElementById('select-destination');
      const chosenOpts = selectDestEl
        ? Array.from(selectDestEl.selectedOptions || []).filter(
            (o) => o.value && o.value !== 'ANYWHERE'
          )
        : [];
      const destLabel =
        chosenOpts.length === 1
          ? String(chosenOpts[0].textContent || '').trim()
          : chosenOpts.length > 1
            ? chosenOpts
                .map((o) => formatDestOptionShortName(o, isHe) || o.value)
                .join(' · ')
            : '';

      const bStr = hasBudgetActive ? String(state.maxWorkdaysOffBudget) : '';
      const owDepEmpty = (lastQEmpty && lastQEmpty.specific_departure_date) || (document.getElementById('input-dep-date') || {}).value || '';
      const owRetEmpty = (lastQEmpty && lastQEmpty.specific_return_date) || (document.getElementById('input-ret-date') || {}).value || owDepEmpty;
      const owWindowPhraseHe = formatOneWayWindowPhrase(owDepEmpty, owRetEmpty, true);
      const owWindowPhraseEn = formatOneWayWindowPhrase(owDepEmpty, owRetEmpty, false);
      const badgeText = isPointsBudgetEmpty
        ? (isHe ? `🪙 יתרת נקודות (${activePtsBalFmt} נק׳)` : `🪙 Points balance (${activePtsBalFmt} pts)`)
        : isBudgetEmpty
          ? (isHe ? `💼 תקציב ימי חופש (עד ${bStr})` : `💼 Workdays Budget (up to ${bStr})`)
          : isTuesdayRoundTripEmpty
            ? (isHe ? '🏷️ מבצע יום שלישי · הלוך־חזור בלבד' : '🏷️ Tuesday Deal · Round-trip only')
            : isCabinFilteredEmpty
              ? (isHe ? `✈️ מחלקת בונוס: ${cabinFilterLabel}` : `✈️ Bonus cabin: ${cabinFilterLabel}`)
              : isOneWayEmpty
                ? (isHe
                    ? (executedDirEmpty === 'INBOUND_ONLY' ? '🛬 כיוון אחד · חזרה לישראל' : '🛫 כיוון אחד · יציאה מישראל')
                    : (executedDirEmpty === 'INBOUND_ONLY' ? '🛬 One way · returning to Israel' : '🛫 One way · leaving Israel'))
                : (isHe ? '✈️ מחכה למשיכת טיסות' : '✈️ Awaiting Flight Sync');
      const headlineText = isPointsBudgetEmpty
        ? (isHe ? 'נמצאו טיסות בונוס, אך הן מעל יתרת הנקודות שלך' : 'Bonus flights found, above your points balance')
        : isBudgetEmpty
          ? (isHe ? 'אין חלונות בתקציב ימי החופש שנבחר' : 'No Windows Within Workdays Budget')
          : isTuesdayRoundTripEmpty
            ? (isHe
                ? 'לא נמצאו טיסות הלוך־חזור במבצע לתאריכים ולמשך שנבחרו'
                : 'No round-trip Tuesday Deal flights found for these dates and duration')
            : isCabinFilteredEmpty
              ? (isHe ? 'אין מושבי בונוס במחלקות שנבחרו' : 'No bonus seats in the selected cabins')
              : isOneWayEmpty
                ? (isHe ? 'אין מושבי בונוס בחלון הזה' : 'No bonus seats in this window')
                : (isHe ? 'מחכה למשיכת טיסות' : 'Awaiting Flight Sync');
      const subText = isPointsBudgetEmpty
        ? (isHe
            ? `${pointsFilteredCnt} הצעות בונוס הוסתרו כי עלות כרטיס בודד בהן גבוהה מיתרת הנקודות שלך (${activePtsBalFmt} נק׳). אפשר להציג גם הצעות מעל היתרה.`
            : `${pointsFilteredCnt} bonus options were hidden because a single ticket exceeds your points balance (${activePtsBalFmt} pts). You can show over-budget options too.`)
        : isBudgetEmpty
          ? (rawHe && isHe
              ? rawHe
              : (!isHe && state.statusMessageEn
                  ? String(state.statusMessageEn)
                  : (isHe
                      ? `לא נמצאו חלונות טיסה בתקציב של עד ${bStr} ימי חופש מהעבודה עבור הבחירה הנוכחית. ניתן להסיר את המגבלה או לבחור ב״✨ החופשה הכי משתלמת בשנה הקרובה״.`
                      : `No flight windows matched a budget of up to ${bStr} workdays off for this selection. Clear the budget filter or try '✨ Best Value Vacation This Year'.`)))
          : isTuesdayRoundTripEmpty
            ? (isHe
                ? 'במבצע יום שלישי של אל על ניתן להזמין הלוך־חזור בלבד. נסו לבחור משך קצר יותר (למשל 2–4 לילות) או להרחיב את טווח התאריכים.'
                : "EL AL's Tuesday Deal applies to round-trip bookings only. Try choosing a shorter duration (e.g. 2–4 nights) or widening the date range.")
            : isCabinFilteredEmpty
              ? (isHe
                  ? (isMultiCabinFilter
                      ? `לא נמצאו מושבי בונוס במחלקות ${cabinFilterLabel} ליעד ולתאריכים האלה. אפשר להציג את כל המחלקות, או להפעיל התראה למחלקות האלה.`
                      : `לא נמצאו מושבי בונוס במחלקת ${cabinFilterLabel} ליעד ולתאריכים האלה. אפשר להציג את כל המחלקות, או להפעיל התראה למחלקה הזאת.`)
                  : (isMultiCabinFilter
                      ? `No ${cabinFilterLabel} bonus seats were found for this destination and these dates. Show all cabins, or turn on an alert for these cabins.`
                      : `No ${cabinFilterLabel} bonus seats were found for this destination and these dates. Show all cabins, or turn on an alert for this cabin.`))
              : isOneWayEmpty
                ? (isHe
                    ? `לא נמצאו טיסות בונוס ${executedDirEmpty === 'INBOUND_ONLY' ? 'בחזרה לישראל' : 'ביציאה מישראל'}${owWindowPhraseHe ? ` ${owWindowPhraseHe}` : ''}. אפשר להרחיב את החלון, או להפעיל התראה ונעדכן כשייפתח מושב.`
                    : `No ${executedDirEmpty === 'INBOUND_ONLY' ? 'return' : 'outbound'} bonus flights were found${owWindowPhraseEn ? ` ${owWindowPhraseEn}` : ''}. Widen the window, or turn on an alert and we'll update you when a seat opens.`)
                : isStandardUnsynced
                  ? isHe
                    ? 'לא נמצאו מושבי בונוס פנויים במאגר עבור היעד והחופשה שנבחרו (מאגר טיסות הבונוס מתעדכן פעם ביום). מומלץ לנסות יעד נוסף או מועד חופשה אחר.'
                    : 'No open award seats are currently available in the database for the selected destination and holiday (the bonus flight database updates once daily). Try another destination or vacation window.'
                  : isHe
                    ? rawHe
                    : String(state.statusMessageEn || 'No matching flights found for the current search filters.');

      const emptyActionButtons = [];
      if (isPointsBudgetEmpty) {
        emptyActionButtons.push(`
            <button type="button" class="btn-secondary" id="btn-show-over-budget">
              ${isHe ? 'הצג גם מעל היתרה' : 'Show over-budget too'}
            </button>
        `);
      }
      if (isBudgetEmpty) {
        emptyActionButtons.push(`
            <button type="button" class="btn-secondary" id="btn-empty-clear-budget">
              ${isHe ? 'הסרת מגבלת תקציב ימי החופש' : 'Clear workdays budget'}
            </button>
        `);
      }
      if (isTuesdayRoundTripEmpty) {
        emptyActionButtons.push(`
            <button type="button" class="btn-secondary" id="btn-empty-tuesday-allow-oneway" data-tuesday-fallback-oneway="true">
              ${isHe ? 'חפש גם כיוון אחד (בתעריף רגיל, ללא 50%)' : 'Also search one-way (regular rate, no 50% off)'}
            </button>
        `);
      }
      if (isCabinFilteredEmpty && !isTuesdayRoundTripEmpty) {
        emptyActionButtons.push(`
            <button type="button" class="btn-secondary" id="btn-empty-show-all-cabins">
              ${isHe ? 'הצגת כל המחלקות' : 'Show all cabins'}
            </button>
        `);
      }
      const emptyFlycardCalloutHtml =
        isPointsBudgetEmpty && !Boolean(state.activeHasFlycard) && flycardUnlockCnt > 0
          ? `
            <div class="empty-flycard-unlock-callout" data-flycard-unlockable="${flycardUnlockCnt}">
              <p class="empty-flycard-unlock-text">${
                isHe
                  ? `עם FLY CARD נמצאו <span class="num" dir="ltr">${flycardUnlockCnt}</span> טיסות שנכנסות ביתרה שלך`
                  : `With FLY CARD, <span class="num" dir="ltr">${flycardUnlockCnt}</span> flights fit within your balance`
              }</p>
              <button type="button" class="btn-points-flycard-unlock" id="btn-enable-flycard-from-empty">
                ${isHe ? 'הפעל תעריף FLY CARD והצג תוצאות' : 'Switch to FLY CARD & show results'}
              </button>
            </div>
          `
          : '';
      const emptyActionsHtml = emptyActionButtons.length > 0 || emptyFlycardCalloutHtml
        ? `
          ${emptyFlycardCalloutHtml}
          ${emptyActionButtons.length > 0 ? `<div class="awaiting-flights-actions">${emptyActionButtons.join('')}</div>` : ''}
        `
        : '';

      const demandCtx = state.lastSearchDemandContext;
      const emptyDemandContextHtml =
        demandCtx && (demandCtx.tier === 'HOT' || demandCtx.tier === 'HIGH')
          ? (() => {
              const ctxCity = isHe
                ? (demandCtx.destination_he || demandCtx.destination_iata || '')
                : (demandCtx.destination_en || demandCtx.destination_iata || '');
              const ctxHead = isHe
                ? `🔥 ${ctxCity ? `${ctxCity} נמצאת` : 'היעד הזה נמצא'} בביקוש שיא בתקופה הזו`
                : `🔥 ${ctxCity || 'This destination'} is in high demand for this period`;
              const ctxSub = isHe
                ? 'מושבי הבונוס לתקופה הזו נחטפים מהר במיוחד באתר. אפשר להפעיל התראה לרגע שיתפנה מושב, או לבדוק חלופות רגועות יותר עם מושבים זמינים כרגע:'
                : 'Bonus seats for this window go quickly on the site. Set an alert for when a seat opens, or explore calmer alternatives with open seats right now:';
              const calmAlts = Array.isArray(demandCtx.calm_alternatives)
                ? demandCtx.calm_alternatives.slice(0, 3)
                : [];
              const calmBtnsHtml =
                calmAlts.length > 0
                  ? `<div class="empty-calm-alts-row">${calmAlts
                      .map((alt) => {
                        const aDest = String(alt.destination_iata || '').trim().toUpperCase();
                        const aYm = String(alt.travel_month || '').trim();
                        const aCity = isHe
                          ? (alt.city_he || aDest)
                          : (alt.city_en || aDest);
                        const aMonth = isHe
                          ? (alt.month_label_he || aYm)
                          : (alt.month_label_en || aYm);
                        return `<button type="button" class="empty-calm-alt-btn" data-calm-dest="${escapeHtml(aDest)}" data-calm-month="${escapeHtml(aYm)}">🟢 ${escapeHtml(aCity)} · ${escapeHtml(aMonth)}</button>`;
                      })
                      .join('')}</div>`
                  : '';
              const openMapLabel = isHe ? '🔥 פתח מפת ביקושים' : '🔥 Open demand map';
              return `
                <div class="empty-demand-context" data-demand-tier="${escapeHtml(demandCtx.tier)}">
                  <strong class="empty-demand-context-head">${escapeHtml(ctxHead)}</strong>
                  <p class="empty-demand-context-sub">${escapeHtml(ctxSub)}</p>
                  ${calmBtnsHtml}
                  <button type="button" class="empty-open-heatmap-btn" data-award-help-action="open-heatmap">${escapeHtml(openMapLabel)}</button>
                </div>
              `;
            })()
          : '';

      container.innerHTML = `
        <div class="awaiting-flights-showcase" role="status" aria-live="polite">
          <div class="awaiting-flights-scrim">
            <div class="awaiting-flights-badges">
              <span class="awaiting-flights-pill">${escapeHtml(badgeText)}</span>
              ${destLabel ? `<span class="awaiting-flights-dest-pill">📍 ${escapeHtml(destLabel)}</span>` : ''}
            </div>
            <h3 class="awaiting-flights-headline">${escapeHtml(headlineText)}</h3>
            <p class="awaiting-flights-sub">${escapeHtml(subText)}</p>
            ${emptyActionsHtml}
            ${emptyDemandContextHtml}
          </div>
        </div>
      `;
      renderInventoryFreshnessBanner();
      if (window.FVP_M6 && typeof window.FVP_M6.onProposalsRendered === 'function') {
        window.FVP_M6.onProposalsRendered();
      }
      return;
    }

    const fallbackBannerHtml = state.weatherFallbackMessageHe
      ? `
        <div class="weather-fallback-card">
          🌤️ ${escapeHtml(isHe ? state.weatherFallbackMessageHe : 'Strict weather filter was relaxed to display the highest-rated weather options for these dates.')}
        </div>
      `
      : '';

    const activeQueryCabins = normalizeSelectedCabins(
      state.lastSearchQuery && state.lastSearchQuery.preferred_cabins
    );
    const filterChipHtml =
      activeQueryCabins.length > 0
        ? `
          <div class="results-filter-chip" role="status">
            <span class="results-filter-chip-label">${escapeHtml(
              isHe
                ? `מחלקה: ${formatCabinListLabel(activeQueryCabins, true)}`
                : `Cabin: ${formatCabinListLabel(activeQueryCabins, false)}`
            )}</span>
            <button type="button" id="btn-clear-cabin-filter" class="results-filter-clear-btn">${
              isHe ? 'הצגת כל המחלקות' : 'Show all cabins'
            }</button>
          </div>
        `
        : '';

    const twoWayList = [];
    const oneWayList = [];
    renderableProposals.forEach((p) => {
      const info = resolveBonusDirectionInfo(p && p.itinerary);
      if (info && info.coverage === 'BOTH_DIRECTIONS') {
        twoWayList.push(p);
      } else {
        oneWayList.push(p);
      }
    });
    const orderedProposals = twoWayList.concat(oneWayList);
    const totalCount = orderedProposals.length;
    const visibleList = state.showAllProposals
      ? orderedProposals
      : orderedProposals.slice(0, INITIAL_PROPOSALS_LIMIT);
    state.visibleRenderableProposals = visibleList;

    const visibleTwoWayCount = Math.min(twoWayList.length, visibleList.length);
    const lastQ = state.lastSearchQuery || null;
    const executedDir = String((lastQ && lastQ.search_direction) || 'ROUND_TRIP')
      .trim()
      .toUpperCase();
    const isOneWayResults =
      executedDir === 'OUTBOUND_ONLY' || executedDir === 'INBOUND_ONLY';
    const showAllCabinsAction = activeQueryCabins.length > 0;
    const lastMode = String((lastQ && lastQ.date_selection_mode) || state.dateSelectionMode || '').toUpperCase();
    const rawLastFlex =
      lastQ && lastQ.flex_days_plus_minus !== undefined && lastQ.flex_days_plus_minus !== null
        ? lastQ.flex_days_plus_minus
        : ((document.getElementById('input-flex-days') || {}).value ?? 2);
    const lastFlex = Number(rawLastFlex);
    const lastDwMode = String((lastQ && lastQ.date_window_mode) || 'EXACT').trim().toUpperCase();
    const showWidenFlexAction =
      !isOneWayResults &&
      lastMode === 'SPECIFIC_DATES' &&
      lastDwMode !== 'FLEXIBLE_RANGE' &&
      Number.isFinite(lastFlex) &&
      lastFlex < 4;
    const groupActionButtons = [];
    if (showAllCabinsAction) {
      groupActionButtons.push(
        `<button type="button" class="results-group-action-btn" data-group-action="show-all-cabins">${
          isHe ? 'הצגת כל המחלקות' : 'Show all cabins'
        }</button>`
      );
    }
    if (showWidenFlexAction) {
      groupActionButtons.push(
        `<button type="button" class="results-group-action-btn" data-group-action="widen-flex-4">${
          isHe ? 'הרחבה ל-±4 ימים' : 'Widen to ±4 days'
        }</button>`
      );
    }
    const groupActionsHtml =
      groupActionButtons.length > 0
        ? `<div class="results-group-divider-actions">${groupActionButtons.join('')}</div>`
        : '';
    const dividerActionsClass = groupActionsHtml ? ' has-group-actions' : '';

    const oneWayResultsHeaderHtml = isOneWayResults
      ? `
        <div class="results-oneway-header" role="status">
          <strong class="results-oneway-header-title">${escapeHtml(
            isHe
              ? `טיסות בונוס בכיוון אחד · ${executedDir === 'INBOUND_ONLY' ? 'חזרה לישראל' : 'יציאה מישראל'}`
              : `One-way bonus flights · ${executedDir === 'INBOUND_ONLY' ? 'returning to Israel' : 'leaving Israel'}`
          )}</strong>
          <p class="results-oneway-header-sub">${escapeHtml(
            isHe
              ? 'מסודר לפי זמינות מושבים ותאריך'
              : 'Sorted by seat availability and date'
          )}</p>
        </div>
      `
      : '';

    const totalBeforeCap = Number(state.totalProposalsBeforeCap || 0);
    const isTruncated = totalBeforeCap > totalCount && totalCount > 0;
    const truncationNoteHtml = isTruncated
      ? `
        <p class="results-truncation-note" role="status">${escapeHtml(
          isHe
            ? `מוצגות ${totalCount} מתוך ${totalBeforeCap} תוצאות. כדי לראות את השאר, צמצמו את התאריכים או את היעדים.`
            : `Showing ${totalCount} of ${totalBeforeCap} results. Narrow the dates or the destinations to see the rest.`
        )}</p>
      `
      : '';

    const oneWayOnlyTopNoticeHtml =
      !isOneWayResults && twoWayList.length === 0 && Number(state.twoWayProposalsBeforeCap || 0) === 0 && visibleList.length > 0
        ? `
          <div class="results-group-divider is-top-notice${dividerActionsClass}" data-results-divider="oneway-only" role="status">
            <div class="results-group-divider-head">
              <strong class="results-group-divider-title">${
                isHe
                  ? 'לא נמצא בונוס בשני הכיוונים. אלה הטיסות עם בונוס בכיוון אחד:'
                  : 'No bonus found in both directions. These flights have a bonus seat in one direction:'
              }</strong>
            </div>
            ${groupActionsHtml}
          </div>
        `
        : '';
    const mixedDividerHtml =
      !isOneWayResults && visibleTwoWayCount > 0 && visibleTwoWayCount < visibleList.length
        ? `
          <div class="results-group-divider${dividerActionsClass}" data-results-divider="oneway" role="separator">
            <div class="results-group-divider-head">
              <strong class="results-group-divider-title">${
                isHe ? 'בונוס בכיוון אחד בלבד' : 'Bonus in one direction only'
              }</strong>
              <p class="results-group-divider-sub">${
                isHe
                  ? 'בטיסות האלה נמצא מושב בונוס רק בהלוך או רק בחזור. את הכיוון השני מזמינים בנפרד.'
                  : 'These flights have a bonus seat in one direction only. Book the other direction separately.'
              }</p>
            </div>
            ${groupActionsHtml}
          </div>
        `
        : '';

    const cardsHtml =
      oneWayResultsHeaderHtml +
      truncationNoteHtml +
      oneWayOnlyTopNoticeHtml +
      visibleList
        .map((p, idx) => {
          const prefix = mixedDividerHtml && idx === visibleTwoWayCount ? mixedDividerHtml : '';
          return (
            prefix +
            renderProposalCardHtml(p, {
              idx,
              proposalKey: `search:${idx}`,
              hideScore: isOneWayResults
            })
          );
        })
        .join('');

    const toggleFeedHtml =
      totalCount > INITIAL_PROPOSALS_LIMIT
        ? `
          <div class="proposals-feed-toggle-wrap">
            <button type="button" class="btn-secondary btn-feed-toggle" data-toggle-all-proposals="true">
              ${
                state.showAllProposals
                  ? (isHe ? `הצג ${INITIAL_PROPOSALS_LIMIT} חלופות מובילות בלבד ▴` : `Show top ${INITIAL_PROPOSALS_LIMIT} proposals only ▴`)
                  : isTruncated
                    ? (isHe ? `הצג את ${totalCount} החלופות המובילות ▾` : `Show the top ${totalCount} proposals ▾`)
                    : (isHe ? `הצג את כל ${totalCount} החלופות ▾` : `Show all ${totalCount} proposals ▾`)
              }
            </button>
          </div>
        `
        : '';

    container.innerHTML = fallbackBannerHtml + filterChipHtml + cardsHtml + toggleFeedHtml;
    renderInventoryFreshnessBanner();
    if (window.FVP_M6 && typeof window.FVP_M6.onProposalsRendered === 'function') {
      window.FVP_M6.onProposalsRendered();
    }
  }

  function setDateMode(mode, opts) {
    const options = opts || {};
    const prevUiMode = getUiDateMode();
    const wantOw = mode === 'ONE_WAY_SEARCH';
    const targetUiMode = wantOw
      ? 'ONE_WAY_SEARCH'
      : (mode === 'SPECIFIC_DATES' ? 'SPECIFIC_DATES' : 'HOLIDAY_DIRECT_INTENT');
    const reqDir = wantOw ? String(options.direction || '').trim().toUpperCase() : '';
    const owDirChanged =
      wantOw &&
      (reqDir === 'OUTBOUND_ONLY' || reqDir === 'INBOUND_ONLY') &&
      reqDir !== state.searchDirection;
    if ((prevUiMode !== targetUiMode || owDirChanged) && state.isDateRangePickerOpen) {
      closeDateRangePicker({ restoreFocus: false });
    }
    const wasOw = isOneWaySearchMode();
    const depEl = document.getElementById('input-dep-date');
    const retEl = document.getElementById('input-ret-date');

    if (wantOw) {
      if (!wasOw && depEl && retEl && drpIsIso(depEl.value) && drpIsIso(retEl.value) && retEl.value > depEl.value) {
        state.savedRoundTripDates = { dep: depEl.value, ret: retEl.value };
      }
      state.dateSelectionMode = 'SPECIFIC_DATES';
      if (reqDir === 'OUTBOUND_ONLY' || reqDir === 'INBOUND_ONLY') {
        state.searchDirection = reqDir;
        state.lastOneWayDirection = reqDir;
      } else {
        state.searchDirection =
          state.lastOneWayDirection === 'INBOUND_ONLY' ? 'INBOUND_ONLY' : 'OUTBOUND_ONLY';
      }
      if (!wasOw) {
        const nextOw =
          state.savedOneWayDates &&
          drpIsIso(state.savedOneWayDates.dep) &&
          drpIsIso(state.savedOneWayDates.ret) &&
          state.savedOneWayDates.ret >= state.savedOneWayDates.dep
            ? state.savedOneWayDates
            : computeDefaultOneWayWindow(
                state.searchDirection,
                state.savedRoundTripDates && state.savedRoundTripDates.dep,
                state.savedRoundTripDates && state.savedRoundTripDates.ret
              );
        const restoredTarget = drpIsIso(nextOw.target)
          ? nextOw.target
          : addDaysIso(nextOw.dep, Math.floor(drpDiffDays(nextOw.dep, nextOw.ret) / 2));
        const restoredFlex =
          nextOw.flex !== undefined && nextOw.flex !== null
            ? normalizeOneWayFlexDays(nextOw.flex)
            : (nextOw.dep === nextOw.ret ? 0 : normalizeOneWayFlexDays(state.oneWayFlexDays));
        state.oneWayTargetDate = restoredTarget;
        state.oneWayFlexDays = restoredFlex;
        state.savedOneWayDates = {
          target: restoredTarget,
          flex: restoredFlex,
          dep: nextOw.dep,
          ret: nextOw.ret
        };
        if (depEl) depEl.value = nextOw.dep;
        if (retEl) retEl.value = nextOw.ret;
      }
    } else {
      if (wasOw && depEl && retEl && drpIsIso(depEl.value)) {
        const curRet = drpIsIso(retEl.value) && retEl.value >= depEl.value ? retEl.value : depEl.value;
        const curTarget = drpIsIso(state.oneWayTargetDate)
          ? state.oneWayTargetDate
          : addDaysIso(depEl.value, Math.floor(drpDiffDays(depEl.value, curRet) / 2));
        state.savedOneWayDates = {
          target: curTarget,
          flex: normalizeOneWayFlexDays(state.oneWayFlexDays),
          dep: depEl.value,
          ret: curRet
        };
      }
      const normMode = mode === 'SPECIFIC_DATES' ? 'SPECIFIC_DATES' : 'HOLIDAY_DIRECT_INTENT';
      state.dateSelectionMode = normMode;
      state.searchDirection = 'ROUND_TRIP';
      if (depEl && retEl) {
        if (
          wasOw &&
          state.savedRoundTripDates &&
          drpIsIso(state.savedRoundTripDates.dep) &&
          drpIsIso(state.savedRoundTripDates.ret) &&
          state.savedRoundTripDates.ret > state.savedRoundTripDates.dep
        ) {
          depEl.value = state.savedRoundTripDates.dep;
          retEl.value = state.savedRoundTripDates.ret;
        } else if (drpIsIso(depEl.value) && (!drpIsIso(retEl.value) || retEl.value <= depEl.value)) {
          retEl.value = addDaysIso(depEl.value, 7);
        }
      }
    }

    const normMode = state.dateSelectionMode;
    const isOw = isOneWaySearchMode();
    const uiMode = getUiDateMode();

    document.querySelectorAll('.mode-tab-btn').forEach((btn) => {
      const active = btn.getAttribute('data-mode') === uiMode;
      btn.classList.toggle('active', active);
      btn.setAttribute('aria-selected', active ? 'true' : 'false');
    });

    const cOwDir = document.getElementById('controls-one-way-direction');
    const cOwDate = document.getElementById('controls-one-way-date-window');
    const cHoliday = document.getElementById('controls-holiday-direct');
    const cHolidayDur = document.getElementById('controls-holiday-duration');
    const cSpec = document.getElementById('controls-specific-dates');
    const cDateFlex = document.getElementById('controls-date-flex-drawer');
    const cVacType = document.getElementById('vacation-type-filter-panel');

    if (cOwDir) {
      cOwDir.hidden = !isOw;
      cOwDir.style.display = isOw ? 'grid' : 'none';
    }
    syncOneWayDirectionButtons();
    if (cHoliday) cHoliday.style.display = (normMode === 'HOLIDAY_DIRECT_INTENT' && !isOw) ? 'grid' : 'none';
    if (cHolidayDur) {
      cHolidayDur.style.display =
        normMode === 'HOLIDAY_DIRECT_INTENT' && !isOw && state.smartPreset !== 'WEEKEND_GETAWAY'
          ? 'flex'
          : 'none';
    }
    if (cSpec) {
      cSpec.style.display = normMode === 'SPECIFIC_DATES' ? 'grid' : 'none';
      cSpec.classList.toggle('is-oneway-mode', isOw);
      cSpec.classList.toggle('is-flexible-mode', !isOw && normMode === 'SPECIFIC_DATES' && state.dateWindowMode === 'FLEXIBLE_RANGE');
    }
    if (cOwDate) cOwDate.hidden = !isOw;
    if (cDateFlex) {
      cDateFlex.style.display =
        normMode === 'SPECIFIC_DATES' && !isOw && state.dateWindowMode !== 'FLEXIBLE_RANGE'
          ? 'flex'
          : 'none';
    }
    if (cVacType) {
      cVacType.hidden = isOw;
      cVacType.style.display = isOw ? 'none' : '';
    }

    syncFlexibleRangeControlsUi();
    syncSmartSearchUi();
    syncDateRangeTriggers();
    syncOneWayFlexButtons();
    syncWorkplaceHolidayControlsVisibility();
    syncDateFlexPresetsUi();
    syncDurationPresetsUi();
    syncSearchFiltersSummary();
    syncPlanningModeUi();
    renderProfileControls();
    persistOneWayUiState();
    syncSearchDirtyState();
  }

  function syncPlanningModeUi() {
    const isWp = isWorkplaceModeProfile(state.profile);
    const isHe = state.locale === 'he';
    const modeStr = isWp ? 'workplace' : 'family';

    const shell = document.getElementById('dashboard-shell');
    if (shell) {
      shell.setAttribute('data-planning-mode', modeStr);
    }

    const calZone = document.getElementById('zone-calendar');
    if (calZone) {
      calZone.setAttribute('data-calendar-mode', modeStr);
    }
    const moeCol = document.getElementById('calendar-col-moe');
    if (moeCol) {
      if (isWp) moeCol.setAttribute('aria-hidden', 'true');
      else moeCol.removeAttribute('aria-hidden');
    }
    const btnSyncMoe = document.getElementById('btn-sync-moe-year');
    if (btnSyncMoe) {
      btnSyncMoe.hidden = isWp;
      if (isWp) btnSyncMoe.setAttribute('aria-hidden', 'true');
      else btnSyncMoe.removeAttribute('aria-hidden');
    }

    document.title = isWp
      ? (isHe
          ? 'BonusFlights | מתכנן חופשות חכם לפי חגי המשק וכרטיסי בונוס אל על'
          : 'BonusFlights | Smart Workplace Holiday & EL AL Award Planner')
      : (isHe
          ? 'BonusFlights | מתכנן חופשות משפחתיות חכם וכרטיסי בונוס אל על'
          : 'BonusFlights | Smart Family Vacation & EL AL Award Planner');

    const headerTitleLocal = document.getElementById('header-title-local');
    if (headerTitleLocal) {
      headerTitleLocal.textContent = isHe
        ? 'מוצאים חופשות וכרטיסי בונוס באל על'
        : 'Smart Vacations & EL AL Bonus Seats';
    }
    const headerSubtitle = document.getElementById('header-subtitle');
    if (headerSubtitle) {
      headerSubtitle.textContent = isHe
        ? 'מינימום ימי חופש. מקסימום כרטיסי בונוס.'
        : 'Minimum days off. Maximum bonus tickets.';
    }

    const calLbl = document.getElementById('label-menu-calendar');
    if (calLbl && !state.isCalendarVisible) {
      calLbl.textContent = isHe ? 'לוח חגים וחופשות' : 'Calendar & Holidays';
    }

    const heroSection = document.getElementById('vacation-hero');
    if (heroSection) {
      heroSection.setAttribute(
        'aria-label',
        isHe
          ? 'פתיח BonusFlights לתכנון חופשות'
          : 'BonusFlights vacation planner overview'
      );
    }
    const heroEyebrowLead = document.getElementById('hero-eyebrow-lead');
    const heroEyebrowAccent = document.getElementById('hero-eyebrow-accent');
    if (heroEyebrowLead && heroEyebrowAccent) {
      heroEyebrowLead.textContent = isHe ? 'מינימום ימי חופש.' : 'Minimum days off.';
      heroEyebrowAccent.textContent = isHe ? 'מקסימום כרטיסי בונוס.' : 'Maximum bonus tickets.';
    } else {
      const heroEyebrow = document.getElementById('hero-eyebrow');
      if (heroEyebrow) {
        heroEyebrow.textContent = isHe
          ? 'מינימום ימי חופש. מקסימום כרטיסי בונוס.'
          : 'Minimum days off. Maximum bonus tickets.';
      }
    }

    const labelDirectHoliday = document.getElementById('label-direct-holiday');
    if (labelDirectHoliday) {
      labelDirectHoliday.textContent = isHe
        ? 'בחרו חג או תנו לנו למצוא את המשתלמת ביותר:'
        : 'Pick a holiday or let us find the best value:';
    }

    syncSearchCtaUi();

    const zProfile = document.getElementById('zone-profile-title');
    if (zProfile) {
      zProfile.textContent = isHe ? 'מי טס איתך?' : "Who's flying with you?";
    }

    const childrenSummaryTitle = document.getElementById('profile-children-summary-title');
    if (childrenSummaryTitle) {
      childrenSummaryTitle.textContent = isHe ? 'ילדים' : 'Children';
    }

    syncApplyProfileButtonLabel();

    const authDeleteConfirmText = document.getElementById('auth-delete-confirm-text');
    if (authDeleteConfirmText) {
      authDeleteConfirmText.textContent = isWp
        ? (isHe
            ? 'למחוק לצמיתות את נתוני הפרופיל השמורים בחשבון?'
            : 'Permanently delete your saved profile data?')
        : (isHe
            ? 'למחוק לצמיתות את נתוני המשפחה השמורים בחשבון?'
            : 'Permanently delete your saved family data?');
    }

    const calTitle = document.getElementById('zone-calendar-title');
    if (calTitle) {
      calTitle.textContent = isWp
        ? (isHe ? 'לוח חגים ומועדים במשק הישראלי' : 'Israeli Public & Workplace Holidays')
        : (isHe
            ? 'לוח חופשות משרד החינוך ולוח חגים ומועדים במשק'
            : 'School Vacations & Public / Workplace Holidays');
    }

    syncWorkplaceHolidayControlsVisibility();
  }

  function applyLocaleStrings() {
    const isHe = state.locale === 'he';
    const dataAttr = isHe ? 'data-he' : 'data-en';
    const ariaAttr = isHe ? 'data-aria-he' : 'data-aria-en';

    document.querySelectorAll('[data-he][data-en]').forEach((el) => {
      const txt = el.getAttribute(dataAttr);
      if (txt !== null) {
        el.textContent = txt;
      }
    });

    document.querySelectorAll('[data-aria-he][data-aria-en]').forEach((el) => {
      const ariaTxt = el.getAttribute(ariaAttr);
      if (ariaTxt) {
        el.setAttribute('aria-label', ariaTxt);
      }
    });

    const brandEl = document.getElementById('header-brand');
    if (brandEl) {
      brandEl.setAttribute('title', isHe ? 'BonusFlights — חזרה לדף הבית' : 'BonusFlights — Return to Home');
    }

    const headerLocaleBtn = document.getElementById('btn-header-locale');
    if (headerLocaleBtn) {
      headerLocaleBtn.setAttribute('title', isHe ? 'Switch to English' : 'החלפה לעברית');
    }

    syncPlanningModeUi();
    populateHolidaySelector(state.upcomingHolidays, {
      preserveSelection: true,
      applyDurationDefault: false
    });
    syncWorkplaceHolidayControlsVisibility();

    const vtTitle = document.getElementById('vacation-type-title');
    if (vtTitle) {
      vtTitle.textContent = isHe
        ? '🌤️ סגנון חופשה ומזג אוויר:'
        : '🌤️ Vacation Style & Weather:';
    }
    const vtHint = document.getElementById('vacation-type-hint');
    if (vtHint) {
      vtHint.textContent = isHe
        ? 'בחרו סגנון אחד או יותר ונדרג למעלה את היעדים הכי מתאימים'
        : 'Pick one or more styles to rank best-fit destinations higher';
    }
    const zSearch = document.getElementById('zone-search-title');
    if (zSearch) {
      zSearch.textContent = isHe
        ? 'חיפוש חופשה וכרטיסי בונוס'
        : 'Search Vacations & Bonus Seats';
    }

    syncFlexibleRangeControlsUi();
    syncSmartSearchUi();
    syncDateFlexPresetsUi();
    syncDurationPresetsUi();
    syncSearchFiltersSummary();
    renderDestinationMultiSelect();
    if (state.isDateRangePickerOpen) {
      renderDateRangePopover();
    }
    setCalendarVisibility(state.isCalendarVisible, { focusContent: false, restoreFocus: false });
    renderProfileControls();
    renderCalendarTable();
    renderWorkplaceCalendarTable();
    renderInventoryFreshnessBanner();
    renderFlycardUndoBanner();
    renderGuestPersonalizeBanner();
    renderPointsBudgetBanner();
    renderResultsSortBar();
    renderProposals();
    renderSearchLoadingUi();
    if (state.isBookingHandoffOpen && state.bookingHandoffProposal) {
      renderBookingHandoffModalContent();
    }
    if (state.isSharePlanOpen && state.sharePlanProposal) {
      renderSharePlanModalContent();
    }
    renderTuesdayDealStrip();
    if (state.isTuesdayDealOpen) {
      renderTuesdayDealModalContent();
    }
    const tuesdayNoticeEl = document.getElementById('tuesday-prefilled-notice');
    if (
      tuesdayNoticeEl &&
      !tuesdayNoticeEl.hidden &&
      !tuesdayNoticeEl.hasAttribute('hidden') &&
      (state.tuesdayPrefillNoticeHe || state.tuesdayPrefillNoticeEn)
    ) {
      tuesdayNoticeEl.textContent = isHe
        ? state.tuesdayPrefillNoticeHe
        : state.tuesdayPrefillNoticeEn;
    }
    syncDateRangeTriggers();
    if (state.isDateRangePickerOpen) {
      renderDateRangePopover();
    }
    syncSearchCtaUi();
    if (window.FVP_M6 && typeof window.FVP_M6.onLocaleChanged === 'function') {
      window.FVP_M6.onLocaleChanged(state.locale);
    }
  }

  function collectActiveFrameworksCsv() {
    if (!state.profile || !Array.isArray(state.profile.children)) return '';
    const fws = state.profile.children
      .map((c) => (c && c.framework_type ? String(c.framework_type).trim() : ''))
      .filter(Boolean);
    return fws.join(',');
  }

  function refreshClientHolidaysOnProfileEdit() {
    latestHolidayFetchSeq += 1;
    const refIso = getAsOfOverrideIso() || getReferenceToday();
    const isWp = isWorkplaceModeProfile(state.profile);
    const nextMode = isWp ? 'workplace' : 'family';
    const modeChanged = state.lastPlanningMode !== nextMode;
    state.lastPlanningMode = nextMode;
    if (modeChanged && !state.userEditedMaxNights) {
      state.userEditedMinNights = false;
    }
    if (isWp) {
      state.workplaceCatalog = buildUpcomingWorkplaceCatalogClient(refIso);
      state.upcomingHolidays = buildUpcomingWorkplaceHolidaysClient(refIso);
    } else {
      state.upcomingHolidays = buildUpcomingHolidaysClient(refIso, state.profile);
    }
    populateHolidaySelector(state.upcomingHolidays, {
      preserveSelection: true,
      applyDurationDefault: !state.userEditedMaxNights && !state.userEditedMinNights
    });
  }

  async function scrubBrowserClientState() {
    try {
      sessionStorage.clear();
    } catch (_e1) {
      // Ignore storage access errors in restricted contexts
    }
    try {
      const keepIgnoreAnalytics =
        typeof localStorage !== 'undefined' &&
        localStorage.getItem('fvp_ignore_analytics_v1') === '1';
      const keepWhatsNewSeen =
        typeof localStorage !== 'undefined'
          ? localStorage.getItem('fvp_whats_new_seen_v1')
          : null;
      localStorage.clear();
      if (keepIgnoreAnalytics) {
        localStorage.setItem('fvp_ignore_analytics_v1', '1');
      }
      if (keepWhatsNewSeen !== null) {
        localStorage.setItem('fvp_whats_new_seen_v1', keepWhatsNewSeen);
      }
    } catch (_e2) {
      // Ignore storage access errors in restricted contexts
    }
    if (typeof caches !== 'undefined' && typeof caches.keys === 'function') {
      try {
        const cacheNames = await caches.keys();
        await Promise.all(
          cacheNames.map(async (cName) => {
            const cacheObj = await caches.open(cName);
            const reqs = await cacheObj.keys();
            await Promise.all(
              reqs.map((req) => {
                try {
                  const u = new URL(req.url);
                  if (
                    u.pathname.startsWith('/api/') ||
                    u.pathname.startsWith('/admin/')
                  ) {
                    return cacheObj.delete(req);
                  }
                } catch (_uErr) {
                  // Ignore non-URL cache entries
                }
                return false;
              })
            );
          })
        );
      } catch (_cErr) {
        // Ignore CacheStorage errors
      }
    }
  }

  function captureSearchSnapshotForOAuth() {
    const selectHolidayEl = document.getElementById('select-direct-holiday');
    const selectedHolidayOpt =
      selectHolidayEl && selectHolidayEl.selectedOptions && selectHolidayEl.selectedOptions[0];
    const directTargetYear =
      selectedHolidayOpt && selectedHolidayOpt.dataset && selectedHolidayOpt.dataset.year
        ? Number(selectedHolidayOpt.dataset.year)
        : null;
    const depEl = document.getElementById('input-dep-date');
    const retEl = document.getElementById('input-ret-date');
    return {
      dateSelectionMode: state.dateSelectionMode || 'SPECIFIC_DATES',
      dateWindowMode: state.dateWindowMode || 'EXACT',
      searchDirection: state.searchDirection || 'ROUND_TRIP',
      selectedDestinations: getSelectedDestinationCodes().filter((c) => c && c !== 'ANYWHERE'),
      directHolidayCode: (selectHolidayEl && selectHolidayEl.value) || 'BEST_YEAR_MAXIMIZER',
      directTargetYear,
      smartPreset: state.smartPreset || 'BEST_YEAR_MAXIMIZER',
      weekendFlexDays: Number(state.weekendFlexDays ?? 1),
      weekendTimeframe: state.weekendTimeframe || null,
      specificDepDate: depEl ? String(depEl.value || '') : '',
      specificRetDate: retEl ? String(retEl.value || '') : '',
      flexWindowStart: state.flexWindowStart || null,
      flexWindowEnd: state.flexWindowEnd || null,
      flexMinNights: Number(state.flexMinNights || 6),
      flexMaxNights: Number(state.flexMaxNights || 8),
      oneWayTargetDate: state.oneWayTargetDate || null,
      oneWayFlexDays: normalizeOneWayFlexDays(state.oneWayFlexDays),
      selectedCabins: normalizeSelectedCabins(state.selectedCabins),
      sortBy: state.sortBy || 'RECOMMENDED',
      hadExecutedSearch: Boolean(state.hasExecutedSearch)
    };
  }

  function restoreSearchSnapshotFromOAuth(snap) {
    if (!snap || typeof snap !== 'object') return;
    const dir = String(snap.searchDirection || 'ROUND_TRIP').trim().toUpperCase();
    const isOw = dir === 'OUTBOUND_ONLY' || dir === 'INBOUND_ONLY';
    if (isOw) {
      if (snap.oneWayTargetDate && drpIsIso(snap.oneWayTargetDate)) {
        state.oneWayTargetDate = snap.oneWayTargetDate;
      }
      if (snap.oneWayFlexDays !== undefined && snap.oneWayFlexDays !== null) {
        state.oneWayFlexDays = normalizeOneWayFlexDays(snap.oneWayFlexDays);
      }
      setDateMode('ONE_WAY_SEARCH', { direction: dir });
    } else {
      const dMode =
        String(snap.dateSelectionMode || '').toUpperCase() === 'HOLIDAY_DIRECT_INTENT'
          ? 'HOLIDAY_DIRECT_INTENT'
          : 'SPECIFIC_DATES';
      setDateMode(dMode);
      if (dMode === 'SPECIFIC_DATES') {
        const dwMode =
          String(snap.dateWindowMode || '').toUpperCase() === 'FLEXIBLE_RANGE'
            ? 'FLEXIBLE_RANGE'
            : 'EXACT';
        if (dwMode === 'FLEXIBLE_RANGE') {
          if (snap.flexWindowStart) state.flexWindowStart = snap.flexWindowStart;
          if (snap.flexWindowEnd) state.flexWindowEnd = snap.flexWindowEnd;
          if (snap.flexMinNights) state.flexMinNights = Number(snap.flexMinNights);
          if (snap.flexMaxNights) state.flexMaxNights = Number(snap.flexMaxNights);
        }
        setDateWindowMode(dwMode);
      } else {
        const sp = String(snap.smartPreset || 'BEST_YEAR_MAXIMIZER');
        if (snap.weekendFlexDays !== undefined && snap.weekendFlexDays !== null) {
          state.weekendFlexDays = Math.max(0, Math.min(2, Number(snap.weekendFlexDays)));
        }
        state.weekendTimeframe = normalizeWeekendTimeframeValue(snap.weekendTimeframe);
        if (sp === 'WEEKEND_GETAWAY') {
          setSmartPreset('WEEKEND_GETAWAY');
        } else if (sp === 'BEST_YEAR_MAXIMIZER') {
          setSmartPreset('BEST_YEAR_MAXIMIZER');
        } else {
          setSmartPreset('HOLIDAY_PICKER', { holidayCode: snap.directHolidayCode });
          const holSel = document.getElementById('select-direct-holiday');
          if (holSel && snap.directHolidayCode) {
            const matchIdx = Array.from(holSel.options || []).findIndex(
              (o) =>
                String(o.value) === String(snap.directHolidayCode) &&
                (!snap.directTargetYear ||
                  !o.dataset ||
                  !o.dataset.year ||
                  String(o.dataset.year) === String(snap.directTargetYear))
            );
            if (matchIdx >= 0) {
              holSel.selectedIndex = matchIdx;
              state.userSelectedHoliday = true;
            }
          }
        }
      }
    }
    const depEl = document.getElementById('input-dep-date');
    const retEl = document.getElementById('input-ret-date');
    if (depEl && snap.specificDepDate) depEl.value = snap.specificDepDate;
    if (retEl && snap.specificRetDate) retEl.value = snap.specificRetDate;
    if (Array.isArray(snap.selectedDestinations)) {
      state.selectedDestinations = snap.selectedDestinations
        .map((c) => String(c || '').trim().toUpperCase())
        .filter((c) => c && c !== 'ANYWHERE');
      syncNativeSelectFromDestState();
      renderDestinationMultiSelect();
    }
    if (Array.isArray(snap.selectedCabins)) {
      state.selectedCabins = normalizeSelectedCabins(snap.selectedCabins);
      syncCabinPills();
    }
    state.sortBy = normalizeSortByValue(snap.sortBy);
    syncDateRangeTriggers();
    syncSearchFiltersSummary();
  }

  function startGoogleSignIn(options) {
    const opts = options && typeof options === 'object' ? options : {};
    const activateFlycard = Boolean(opts.activateFlycard);
    const source = opts.source ? String(opts.source) : null;
    const canSignIn = Boolean(
      state.auth && (state.auth.oauthConfigured || state.auth.testMode)
    );
    if (!canSignIn) {
      state.authNoticeHe =
        'התחברות Google טרם הוגדרה בשרת זה (נדרשת הגדרת GOOGLE_OAUTH_CLIENT_ID בקובץ auth.env). ניתן להמשיך לחפש חופשות כאורחים.';
      state.authNoticeEn =
        'Google OAuth 2.0 is not configured on this server yet (set GOOGLE_OAUTH_CLIENT_ID in auth.env). You can continue searching as a guest.';
      renderAuthControls();
      setAuthPopoverOpen(true);
      return;
    }

    syncProfileStateFromDom();
    const hasDraftChanges = Boolean(
      state.profile &&
        (state.profileDirty ||
          Number(state.profile.adults_count || 2) !== 2 ||
          Number(state.profile.matmid_points_balance || 0) > 0 ||
          Boolean(state.profile.has_flycard) ||
          (Array.isArray(state.profile.children) && state.profile.children.length > 0))
    );
    if ((hasDraftChanges || activateFlycard) && state.profile) {
      try {
        sessionStorage.setItem(
          'fvp_pending_oauth_draft',
          JSON.stringify({
            ts: Date.now(),
            adults_count: state.profile.adults_count,
            matmid_points_balance: state.profile.matmid_points_balance,
            has_flycard: Boolean(state.profile.has_flycard),
            children: (state.profile.children || []).map((c) => ({
              child_age_years: Number(c.child_age_years ?? 6),
              framework_type: c.framework_type || null
            })),
            activate_flycard: activateFlycard,
            activate_flycard_source: source,
            source: source,
            last_search_snapshot: captureSearchSnapshotForOAuth()
          })
        );
      } catch (_sErr) {
        // Ignore sessionStorage quota/privacy restrictions
      }
    }
    try {
      sessionStorage.setItem('bf_meta_oauth_pending', String(Date.now()));
    } catch (_mErr) {
      // Ignore sessionStorage restrictions
    }
    const loginUrl = `/api/v1/auth/google/login?lang=${encodeURIComponent(state.locale)}`;
    window.location.assign(loginUrl);
  }

  async function handleSignOut() {
    try {
      await apiSend('POST', '/api/v1/auth/logout', {});
    } catch (_logoutErr) {
      // Always complete client-side scrub even if session already expired
    }
    state.auth = {
      authenticated: false,
      isAdmin: false,
      oauthConfigured: Boolean(state.auth && state.auth.oauthConfigured),
      testMode: Boolean(state.auth && state.auth.testMode),
      csrfToken: null,
      user: null
    };
    state.adminBonusSync = null;
    state.isAdminSyncExpanded = true;
    state.isAdminSyncRefreshing = false;
    state.notificationsOptIn = false;
    syncMarketingStateFromUser(null);
    renderMarketingControls();
    state.authNoticeHe = null;
    state.authNoticeEn = null;
    state.saveFeedbackHe = null;
    state.saveFeedbackEn = null;
    state.confirmingDeleteProfile = false;
    state.validationErrorHe = null;
    state.validationErrorEn = null;
    state.profile = createCleanGuestProfile();
    state.profileDirty = false;
    state.lastPlanningMode = 'workplace';
    state.userSelectedHoliday = false;
    state.userEditedMaxNights = false;
    state.userEditedMinNights = false;
    state.calendarData = null;
    state.proposals = [];
    state.totalProposalsBeforeCap = 0;
    state.twoWayProposalsBeforeCap = 0;
    state.hasExecutedSearch = false;
    state.lastExecutedSearchSnapshot = null;
    state.isSearchDirty = false;
    syncSearchCtaUi();
    state.lastSearchProfile = null;
    state.showAllProposals = false;
    state.ignorePointsBudget = false;
    state.flycardUndoState = null;
    state.pointsBudgetFilteredCount = 0;
    state.flycardUnlockableCount = 0;
    state.activeHasFlycard = false;
    state.activeMatmidPointsBalance = 0;
    state.sortBy = 'RECOMMENDED';
    state.weekendTimeframe = null;
    state.selectedCabins = [];
    syncCabinPills();

    setDateMode('SPECIFIC_DATES');
    state.savedOneWayDates = null;
    state.oneWayTargetDate = null;
    state.oneWayFlexDays = DEFAULT_ONE_WAY_FLEX_DAYS;
    state.savedRoundTripDates = null;
    await scrubBrowserClientState();
    syncPlanningModeUi();
    renderProfileControls();
    renderFlycardUndoBanner();
    renderGuestPersonalizeBanner();
    renderPointsBudgetBanner();
    renderResultsSortBar();
    renderCalendarTable();
    renderWorkplaceCalendarTable();
    renderInventoryFreshnessBanner();
    await refreshUpcomingHolidaysFromServer(true);
    await loadCalendarForSchoolYear();
    renderProposals();
    syncSearchFiltersSummary();
  }

  async function handleDeleteSavedProfile() {
    if (!state.auth || !state.auth.authenticated) return;
    try {
      await apiSend('DELETE', '/api/v1/profile', {});
      state.profile = createCleanGuestProfile();
      state.profileDirty = false;
      state.lastPlanningMode = 'workplace';
      state.userSelectedHoliday = false;
      state.userEditedMaxNights = false;
      state.userEditedMinNights = false;
      state.calendarData = null;
      state.confirmingDeleteProfile = false;
      state.validationErrorHe = null;
      state.validationErrorEn = null;
      state.proposals = [];
      state.totalProposalsBeforeCap = 0;
      state.twoWayProposalsBeforeCap = 0;
      state.lastSearchProfile = null;
      state.showAllProposals = false;
      state.ignorePointsBudget = false;
      state.flycardUndoState = null;
      state.pointsBudgetFilteredCount = 0;
      state.flycardUnlockableCount = 0;
      state.activeHasFlycard = false;
      state.activeMatmidPointsBalance = 0;
      state.sortBy = 'RECOMMENDED';
      state.weekendTimeframe = null;
      state.saveFeedbackHe = '✓ הנתונים השמורים נמחקו מהחשבון.';
      state.saveFeedbackEn = '✓ Saved profile data deleted from your account.';
      setDateMode('SPECIFIC_DATES');
      state.savedOneWayDates = null;
      state.oneWayTargetDate = null;
      state.oneWayFlexDays = DEFAULT_ONE_WAY_FLEX_DAYS;
      state.savedRoundTripDates = null;
      await scrubBrowserClientState();
      syncPlanningModeUi();
      renderProfileControls();
      renderCalendarTable();
      renderWorkplaceCalendarTable();
      renderProposals();
      await refreshUpcomingHolidaysFromServer(true);
      await loadCalendarForSchoolYear();
      applyCabinFilterForProgrammaticSearch(null);
      await runVacationSearch();
    } catch (err) {
      if (err && err.status === 401) {
        await handleSignOut();
      }
    }
  }

  async function refreshUpcomingHolidaysFromServer(applyDefaultNights) {
    const myFetchSeq = ++latestHolidayFetchSeq;
    const refIso = getReferenceToday();
    const asOfOverride = getAsOfOverrideIso();
    const effectiveAsOf = asOfOverride || refIso;
    const isWp = isWorkplaceModeProfile(state.profile);
    const nextMode = isWp ? 'workplace' : 'family';
    const modeChanged = state.lastPlanningMode !== nextMode;
    state.lastPlanningMode = nextMode;
    if (modeChanged && !state.userEditedMaxNights) {
      state.userEditedMinNights = false;
    }

    let fetchedHolidays = null;
    if (isWp) {
      try {
        const upcomingRes = await apiGet(
          `/api/v1/workplace-calendar/upcoming?as_of=${encodeURIComponent(effectiveAsOf)}`
        );
        if (myFetchSeq !== latestHolidayFetchSeq || isWorkplaceModeProfile(state.profile) !== isWp) return;
        if (upcomingRes && Array.isArray(upcomingRes.holidays) && upcomingRes.holidays.length > 0) {
          fetchedHolidays = upcomingRes.holidays;
        }
        if (
          upcomingRes &&
          Array.isArray(upcomingRes.holiday_groups) &&
          upcomingRes.holiday_groups.length > 0
        ) {
          state.workplaceCatalog = {
            best_year_option: upcomingRes.best_year_option || null,
            holiday_groups: upcomingRes.holiday_groups,
            catalog_count: upcomingRes.catalog_count || 0,
            catalog_items: upcomingRes.catalog_items || []
          };
        } else {
          state.workplaceCatalog = buildUpcomingWorkplaceCatalogClient(effectiveAsOf);
        }
      } catch (_err) {
        if (myFetchSeq !== latestHolidayFetchSeq || isWorkplaceModeProfile(state.profile) !== isWp) return;
        fetchedHolidays = buildUpcomingWorkplaceHolidaysClient(effectiveAsOf);
        state.workplaceCatalog = buildUpcomingWorkplaceCatalogClient(effectiveAsOf);
      }
      if (!fetchedHolidays || fetchedHolidays.length === 0) {
        fetchedHolidays = buildUpcomingWorkplaceHolidaysClient(effectiveAsOf);
      }
      if (!state.workplaceCatalog) {
        state.workplaceCatalog = buildUpcomingWorkplaceCatalogClient(effectiveAsOf);
      }
    } else {
      const fwCsv = collectActiveFrameworksCsv();
      const qs = fwCsv
        ? `?as_of=${encodeURIComponent(effectiveAsOf)}&frameworks=${encodeURIComponent(fwCsv)}`
        : `?as_of=${encodeURIComponent(effectiveAsOf)}`;
      try {
        const upcomingRes = await apiGet(`/api/v1/moe-calendar/upcoming${qs}`);
        if (myFetchSeq !== latestHolidayFetchSeq || isWorkplaceModeProfile(state.profile) !== isWp) return;
        if (upcomingRes && Array.isArray(upcomingRes.holidays) && upcomingRes.holidays.length > 0) {
          fetchedHolidays = upcomingRes.holidays;
        }
      } catch (_err) {
        if (myFetchSeq !== latestHolidayFetchSeq || isWorkplaceModeProfile(state.profile) !== isWp) return;
        fetchedHolidays = buildUpcomingHolidaysClient(effectiveAsOf, state.profile);
      }
      if (!fetchedHolidays || fetchedHolidays.length === 0) {
        fetchedHolidays = buildUpcomingHolidaysClient(effectiveAsOf, state.profile);
      }
    }

    if (myFetchSeq !== latestHolidayFetchSeq || isWorkplaceModeProfile(state.profile) !== isWp) return;
    state.upcomingHolidays = fetchedHolidays;
    populateHolidaySelector(state.upcomingHolidays, {
      preserveSelection: state.userSelectedHoliday,
      applyDurationDefault:
        (Boolean(applyDefaultNights) || modeChanged) &&
        !state.userEditedMaxNights &&
        !state.userEditedMinNights
    });
  }

  async function loadCalendarForSchoolYear(refIsoOverride) {
    const refIso = refIsoOverride || getReferenceToday();
    const currentSy = inferSchoolYearForIso(refIso);
    const calFwCsv = collectActiveFrameworksCsv();
    const calPath = calFwCsv
      ? `/api/v1/moe-calendar/${currentSy}?frameworks=${encodeURIComponent(calFwCsv)}`
      : `/api/v1/moe-calendar/${currentSy}`;
    try {
      state.calendarData = await apiGet(calPath);
    } catch (_calErr) {
      state.calendarData = null;
    }
    renderCalendarTable();
    renderWorkplaceCalendarTable();
  }

  async function loadInitialData() {
    const refIso = getReferenceToday();
    initDefaultManualDates();
    setMobileActiveTab('search', { scrollTop: false });
    const restoredOw = restoreOneWayUiStateFromSession();
    if (restoredOw) {
      state.oneWayFlexDays = normalizeOneWayFlexDays(restoredOw.flex);
      if (drpIsIso(restoredOw.target)) {
        state.oneWayTargetDate = restoredOw.target;
      }
      if (restoredOw.dep && restoredOw.ret) {
        state.savedOneWayDates = {
          target: restoredOw.target || restoredOw.dep,
          flex: state.oneWayFlexDays,
          dep: restoredOw.dep,
          ret: restoredOw.ret
        };
      }
      setDateMode('ONE_WAY_SEARCH', { direction: restoredOw.direction });
      const depEl = document.getElementById('input-dep-date');
      const retEl = document.getElementById('input-ret-date');
      if (depEl && restoredOw.dep) depEl.value = restoredOw.dep;
      if (retEl && restoredOw.ret) retEl.value = restoredOw.ret;
      syncOneWayFlexButtons();
      syncDateRangeTriggers();
      persistOneWayUiState();
    } else {
      setDateMode(getUiDateMode());
    }
    state.validationErrorHe = null;
    state.validationErrorEn = null;
    state.proposals = [];
    state.totalProposalsBeforeCap = 0;
    state.twoWayProposalsBeforeCap = 0;
    state.lastSearchProfile = null;
    state.showAllProposals = false;
    state.profile = createCleanGuestProfile();
    state.lastPlanningMode = 'workplace';
    syncPlanningModeUi();
    syncDestStateFromNativeSelect();
    renderDestinationMultiSelect();
    renderProfileControls();
    state.workplaceCatalog = buildUpcomingWorkplaceCatalogClient(getAsOfOverrideIso() || refIso);
    state.upcomingHolidays = buildUpcomingWorkplaceHolidaysClient(getAsOfOverrideIso() || refIso);
    populateHolidaySelector(state.upcomingHolidays, {
      preserveSelection: state.userSelectedHoliday,
      applyDurationDefault: !state.userEditedMaxNights && !state.userEditedMinNights
    });

    try {
      let sess = null;
      try {
        sess = await apiGet('/api/v1/auth/session');
      } catch (_sessErr) {
        sess = null;
      }
      if (sess) {
        applyPublicInventoryFreshness(sess);
      }

      if (sess && sess.authenticated && sess.user) {
        state.auth = {
          authenticated: true,
          isAdmin: Boolean(sess.is_admin),
          oauthConfigured: Boolean(sess.oauth_configured),
          emailShareConfigured: Boolean(sess.email_share_configured),
          demandHeatmapEnabled: sess.demand_heatmap_enabled !== false,
          testMode: Boolean(sess.test_mode),
          csrfToken: sess.csrf_token || null,
          user: sess.user
        };
        state.adminBonusSync =
          sess.is_admin && sess.admin_bonus_sync ? sess.admin_bonus_sync : null;
        state.notificationsOptIn = Boolean(sess.user.notifications_enabled);
        syncMarketingStateFromUser(sess.user);

        try {
          const metaOauthTs = Number(sessionStorage.getItem('bf_meta_oauth_pending') || 0);
          sessionStorage.removeItem('bf_meta_oauth_pending');
          if (
            metaOauthTs &&
            Date.now() - metaOauthTs < 10 * 60 * 1000 &&
            typeof window.bfMetaTrack === 'function'
          ) {
            window.bfMetaTrack('CompleteRegistration', { status: 'google_oauth' });
          }
        } catch (_mErr) {
          // Ignore sessionStorage restrictions
        }

        const loadedProfile = await apiGet('/api/v1/profile');
        loadedProfile.passenger_loyalty_wallets = [];

        let pendingDraft = null;
        try {
          const rawDraft = sessionStorage.getItem('fvp_pending_oauth_draft');
          sessionStorage.removeItem('fvp_pending_oauth_draft');
          if (rawDraft) {
            const parsedDraft = JSON.parse(rawDraft);
            if (parsedDraft && Date.now() - Number(parsedDraft.ts || 0) < 5 * 60 * 1000) {
              pendingDraft = parsedDraft;
            }
          }
        } catch (_dErr) {
          pendingDraft = null;
        }

        const prevHasFlycard = Boolean(loadedProfile.has_flycard);
        const prevFlycardTier = String(
          loadedProfile.flycard_tier || (prevHasFlycard ? 'FLY_CARD' : 'NONE')
        );
        const wantActivateFlycard = Boolean(pendingDraft && pendingDraft.activate_flycard === true);
        let shouldAutoReSearchAfterOAuth = false;

        if (loadedProfile.is_persisted === false && pendingDraft) {
          loadedProfile.adults_count = Number(pendingDraft.adults_count || 2);
          loadedProfile.matmid_points_balance = Number(pendingDraft.matmid_points_balance || 0);
          loadedProfile.children = Array.isArray(pendingDraft.children)
            ? pendingDraft.children.map((ch) => {
                const ageVal = Number(ch.child_age_years ?? 6);
                return {
                  id: generateClientChildId(),
                  child_name: 'ילד/ה',
                  birth_date: null,
                  child_age_years: ageVal,
                  passenger_Current_type:
                    ageVal < 2 ? 'INFANT_LAP' : ageVal <= 11 ? 'CHILD' : 'YOUTH',
                  framework_type: ch.framework_type || null,
                  school_week_days: 5,
                  holiday_extension_mode: 'NITZANIM_FULL_WITH_JULY',
                  treat_camp_as_vacation: true,
                  bagrut_blackout_dates: []
                };
              })
            : [];
          if (wantActivateFlycard) {
            loadedProfile.has_flycard = true;
            loadedProfile.flycard_tier = 'FLY_CARD';
          }
          try {
            const savedDraft = await apiSend('PUT', '/api/v1/profile', {
              ...loadedProfile,
              notifications_enabled: Boolean(state.notificationsOptIn)
            });
            savedDraft.passenger_loyalty_wallets = [];
            state.profile = savedDraft;
            state.profileDirty = false;
            if (wantActivateFlycard && !prevHasFlycard) {
              state.flycardUndoState = {
                prevHasFlycard,
                prevFlycardTier
              };
            }
            const isWpSaved = isWorkplaceModeProfile(state.profile);
            state.saveFeedbackHe = isWpSaved
              ? '✓ הפרופיל נשמר בחשבון שלך.'
              : '✓ הפרופיל המשפחתי נשמר בחשבון שלך.';
            state.saveFeedbackEn = isWpSaved
              ? '✓ Profile saved to your account.'
              : '✓ Family profile saved to your account.';
          } catch (_autoSaveErr) {
            state.profile = loadedProfile;
            state.profileDirty = true;
          }
          shouldAutoReSearchAfterOAuth = Boolean(
            wantActivateFlycard || (pendingDraft.last_search_snapshot && pendingDraft.last_search_snapshot.hadExecutedSearch)
          );
        } else if (loadedProfile.is_persisted !== false && wantActivateFlycard && !prevHasFlycard) {
          loadedProfile.has_flycard = true;
          loadedProfile.flycard_tier = 'FLY_CARD';
          try {
            const savedFc = await apiSend('PUT', '/api/v1/profile', {
              ...loadedProfile,
              has_flycard: true,
              flycard_tier: 'FLY_CARD',
              notifications_enabled: Boolean(state.notificationsOptIn)
            });
            savedFc.passenger_loyalty_wallets = [];
            state.profile = savedFc;
            state.profileDirty = false;
            state.flycardUndoState = {
              prevHasFlycard,
              prevFlycardTier
            };
          } catch (_fcSaveErr) {
            state.profile = loadedProfile;
            state.profileDirty = true;
          }
          shouldAutoReSearchAfterOAuth = true;
        } else {
          state.profile = loadedProfile;
          state.profileDirty = false;
          if (pendingDraft && (wantActivateFlycard || (pendingDraft.last_search_snapshot && pendingDraft.last_search_snapshot.hadExecutedSearch))) {
            shouldAutoReSearchAfterOAuth = true;
          }
        }

        if (pendingDraft && pendingDraft.last_search_snapshot) {
          state._pendingOAuthSearchSnapshot = pendingDraft.last_search_snapshot;
          state._pendingOAuthAutoSearch = shouldAutoReSearchAfterOAuth;
        } else {
          state._pendingOAuthSearchSnapshot = null;
          state._pendingOAuthAutoSearch = false;
        }
      } else {
        state.auth = {
          authenticated: false,
          isAdmin: false,
          oauthConfigured: Boolean(sess && sess.oauth_configured),
          demandHeatmapEnabled: !sess || sess.demand_heatmap_enabled !== false,
          testMode: Boolean(sess && sess.test_mode),
          csrfToken: null,
          user: null
        };
        state.adminBonusSync = null;
        state.notificationsOptIn = false;
        syncMarketingStateFromUser(null);
        state.flycardUndoState = null;
        state._pendingOAuthSearchSnapshot = null;
        state._pendingOAuthAutoSearch = false;
        try {
          sessionStorage.removeItem('fvp_pending_oauth_draft');
        } catch (_rmErr) {
          // Ignore
        }
        state.profile = createCleanGuestProfile();
        state.profileDirty = false;
      }

      syncPlanningModeUi();
      renderProfileControls();
      renderTuesdayDealStrip();
      await loadTuesdayDealStatus();
      await refreshUpcomingHolidaysFromServer(!state.userEditedMaxNights);
      if (window.FVP_M6 && typeof window.FVP_M6.onAuthLoaded === 'function') {
        window.FVP_M6.onAuthLoaded();
      }
      await loadCalendarForSchoolYear(refIso);
      if (state._pendingOAuthSearchSnapshot) {
        const snapToRestore = state._pendingOAuthSearchSnapshot;
        const autoRun = Boolean(state._pendingOAuthAutoSearch);
        state._pendingOAuthSearchSnapshot = null;
        state._pendingOAuthAutoSearch = false;
        restoreSearchSnapshotFromOAuth(snapToRestore);
        if (autoRun) {
          await runVacationSearch({ isAutoLoad: false });
          return;
        }
      }
      const deepLinkApplied = await applyEmailDeepLinkFromLocation();
      if (deepLinkApplied) {
        syncSearchFiltersSummary();
        return;
      }
      renderProposals();
      syncSearchFiltersSummary();
    } catch (err) {
      console.error('Initialization error:', err);
    }
  }

  async function applyEmailDeepLinkFromLocation() {
    if (typeof window === 'undefined' || !window.location) return false;
    const rawPath = String(window.location.pathname || '/').replace(/\/+$/, '') || '/';
    if (rawPath !== '/') return false;

    const params = new URLSearchParams(window.location.search || '');
    const viewParam = String(params.get('view') || '').trim().toLowerCase();
    if (viewParam) {
      // Dedicated views (e.g. ?view=heatmap, ?view=hunter, ?view=favorites) are routed by m6_features.js
      return false;
    }

    const rawDest = String(params.get('dest') || '').trim();
    const rawDep = String(params.get('dep') || '').trim().slice(0, 10);
    const rawRet = String(params.get('ret') || '').trim().slice(0, 10);
    const rawCabin = String(params.get('cabin') || '').trim();
    const rawHoliday = String(params.get('holiday') || '').trim().toUpperCase();
    const rawFlex = params.get('flex');

    const depIso = drpIsIso(rawDep) ? rawDep : '';
    const retIso = drpIsIso(rawRet) ? rawRet : '';

    const normalizedDests = [];
    if (rawDest) {
      rawDest.split(',').forEach((part) => {
        const norm = normalizeDestCodeForUiSelect(part);
        if (norm && norm !== 'ANYWHERE' && !normalizedDests.includes(norm)) {
          normalizedDests.push(norm);
        }
      });
    }

    const validCabins = [];
    if (rawCabin) {
      rawCabin.split(',').forEach((part) => {
        const c = String(part || '').trim().toUpperCase();
        if (
          (c === 'ECONOMY' || c === 'PREMIUM' || c === 'BUSINESS') &&
          !validCabins.includes(c)
        ) {
          validCabins.push(c);
        }
      });
    }

    let flexDays = null;
    if (rawFlex !== null && String(rawFlex).trim() !== '') {
      const parsedFlex = Number(rawFlex);
      if (Number.isFinite(parsedFlex)) {
        flexDays = Math.max(0, Math.min(7, Math.round(parsedFlex)));
      }
    }

    const hasDeepLink = Boolean(rawDest || depIso || retIso || rawHoliday);
    if (!hasDeepLink) return false;

    const searchParams = {};
    if (normalizedDests.length > 0) {
      searchParams.destination_iatas = normalizedDests;
    } else if (rawDest) {
      state.selectedDestinations = [];
      syncNativeSelectFromDestState();
      renderDestinationMultiSelect();
    }

    if (rawHoliday && !(depIso && retIso)) {
      searchParams.date_selection_mode = 'HOLIDAY_DIRECT_INTENT';
      searchParams.holiday_code = rawHoliday;
    } else if (depIso || retIso) {
      if (depIso) searchParams.departure_date = depIso;
      if (retIso) searchParams.return_date = retIso;
      if (flexDays !== null) {
        searchParams.flex_days = flexDays;
      } else if (depIso && retIso) {
        // Specific trip deep-links from emails must open the exact dates (0 flex) instead of ±2d default
        searchParams.flex_days = 0;
      }
    }

    if (validCabins.length > 0) {
      searchParams.preferred_cabins = validCabins;
    }

    if (typeof window !== 'undefined' && window.innerWidth < 1024) {
      setMobileActiveTab('results');
    }

    if (
      window.FVP_BRIDGE &&
      typeof window.FVP_BRIDGE.applySearchFromHuntOrMatch === 'function'
    ) {
      await window.FVP_BRIDGE.applySearchFromHuntOrMatch(searchParams);
    } else {
      await runVacationSearch({ isAutoLoad: false });
    }
    return true;
  }

  async function runVacationSearch(opts) {
    const isAutoLoad = Boolean(opts && opts.isAutoLoad === true);
    if (
      !(opts && opts.preserveHunterAttribution === true) &&
      !isAutoLoad &&
      window.FVP_M6 &&
      typeof window.FVP_M6.clearHunterSearchAttribution === 'function'
    ) {
      window.FVP_M6.clearHunterSearchAttribution();
    }
    if (state.isDateRangePickerOpen) {
      closeDateRangePicker({ restoreFocus: false });
    }
    syncProfileStateFromDom();
    const criteriaSnapshot = buildSearchCriteriaSnapshot();
    const willPreserveTuesday = Boolean(
      opts && opts.preserveTuesdayNotice === true && !isOneWaySearchMode()
    );
    const nextAllowOwFallback = isOneWaySearchMode()
      ? true
      : !(Boolean(state.tuesdayDealRoundTripOnly) && willPreserveTuesday);
    const inFlightKey = `${criteriaSnapshot}|owFallback:${nextAllowOwFallback ? '1' : '0'}`;
    if (state.isSearching && state.inFlightSearchSnapshot === inFlightKey) {
      return false;
    }

    const hadPreviousResults = Boolean(
      state.hasExecutedSearch &&
        !state.validationErrorHe &&
        !state.validationErrorEn &&
        getRenderableBonusProposals(state.proposals).length > 0
    );
    const prevCancelContext =
      state.isSearching && activeSearchCancelContext
        ? activeSearchCancelContext
        : {
            hasExecutedSearch: Boolean(state.hasExecutedSearch),
            lastExecutedSearchSnapshot: state.lastExecutedSearchSnapshot,
            validationErrorHe: state.validationErrorHe,
            validationErrorEn: state.validationErrorEn
          };

    if (activeSearchAbortController && typeof activeSearchAbortController.abort === 'function') {
      try {
        activeSearchAbortController.abort();
      } catch (_ignoreAbortErr) {
        // Ignore abort errors on already-settled controllers
      }
    }
    const controller = typeof AbortController !== 'undefined' ? new AbortController() : null;
    activeSearchAbortController = controller;
    activeSearchCancelContext = prevCancelContext;

    state.hasExecutedSearch = true;
    state.hasEverExecutedSearch = true;
    state.lastOutboundBookingProposalId = null;
    state.awardHelpStripOpen = false;
    if (!willPreserveTuesday) {
      clearTuesdayPrefillNotice();
    }
    const mySearchSeq = ++latestSearchSeq;
    state.inFlightSearchSnapshot = inFlightKey;
    state.lastExecutedSearchSnapshot = criteriaSnapshot;
    syncSearchDirtyState();
    const destCodes = getSelectedDestinationCodes();
    const selectHolidayEl = document.getElementById('select-direct-holiday');
    const holidayVal =
      (selectHolidayEl && selectHolidayEl.value) || 'BEST_YEAR_MAXIMIZER';
    const selectedHolidayOpt =
      selectHolidayEl && selectHolidayEl.selectedOptions && selectHolidayEl.selectedOptions[0];
    const yearVal =
      selectedHolidayOpt && selectedHolidayOpt.dataset && selectedHolidayOpt.dataset.year
        ? Number(selectedHolidayOpt.dataset.year)
        : undefined;

    const refIso = getReferenceToday();
    const depVal = (document.getElementById('input-dep-date') || {}).value || addDaysIso(refIso, 21);
    const retVal = (document.getElementById('input-ret-date') || {}).value || addDaysIso(refIso, 28);
    const flexRaw = (document.getElementById('input-flex-days') || {}).value;
    const flexVal = flexRaw === '' || flexRaw === undefined ? 2 : Number(flexRaw);
    const minNightsInputVal = Number((document.getElementById('input-min-nights') || {}).value || 4);
    const maxNightsInputVal = Number((document.getElementById('input-max-nights') || {}).value || 7);
    const bridgeDays = Number((document.getElementById('input-bridge-days') || {}).value || 3);
    const isAuthedSearch = Boolean(state.auth && state.auth.authenticated);
    const matmidBalanceVal = isAuthedSearch
      ? Math.max(0, Math.round(Number((state.profile && state.profile.matmid_points_balance) || 0)))
      : 0;
    const hasFlycardVal = isAuthedSearch
      ? Boolean(state.profile && state.profile.has_flycard)
      : false;
    const flycardTierVal = hasFlycardVal
      ? (String((state.profile && state.profile.flycard_tier) || '').trim().toUpperCase() || 'FLY_CARD')
      : 'NONE';

    const weatherModeVal = state.weatherFilterMode || 'SOFT_PRIORITIZE';
    state.weatherFilterMode = weatherModeVal;
    const isOwSearch = isOneWaySearchMode();
    const isFlexRangeSearch =
      !isOwSearch &&
      state.dateSelectionMode === 'SPECIFIC_DATES' &&
      state.dateWindowMode === 'FLEXIBLE_RANGE';
    const isWeekendSearch =
      !isOwSearch &&
      state.dateSelectionMode === 'HOLIDAY_DIRECT_INTENT' &&
      state.smartPreset === 'WEEKEND_GETAWAY';
    const isBestYearSearch =
      !isOwSearch &&
      state.dateSelectionMode === 'HOLIDAY_DIRECT_INTENT' &&
      (state.smartPreset === 'BEST_YEAR_MAXIMIZER' ||
        (!isWeekendSearch && holidayVal === 'BEST_YEAR_MAXIMIZER'));
    const effectiveHolidayCode = isWeekendSearch
      ? 'WEEKEND_GETAWAY'
      : (isBestYearSearch ? 'BEST_YEAR_MAXIMIZER' : holidayVal);

    if (isFlexRangeSearch) {
      ensureDefaultFlexibleRange();
      clampFlexNightsToWindow();
    }

    let effectiveMinNights = minNightsInputVal;
    let effectiveMaxNights = maxNightsInputVal;
    let effectiveDepVal = depVal;
    let effectiveRetVal = retVal;
    let effectiveFlexVal = flexVal;

    if (isFlexRangeSearch) {
      effectiveDepVal = state.flexWindowStart;
      effectiveRetVal = state.flexWindowEnd;
      effectiveMinNights = Number(state.flexMinNights || 6);
      effectiveMaxNights = Number(state.flexMaxNights || 8);
      effectiveFlexVal = 0;
    } else if (isWeekendSearch) {
      const wf = Math.max(0, Math.min(2, Number(state.weekendFlexDays ?? 1)));
      const [wMin, wMax] = WEEKEND_FLEX_NIGHTS_MAP[wf] || [2, 4];
      effectiveFlexVal = wf;
      effectiveMinNights = wMin;
      effectiveMaxNights = wMax;
    } else if (!isOwSearch && state.dateSelectionMode === 'SPECIFIC_DATES') {
      const baseNights = diffDaysIso(depVal, retVal);
      const clampedFlex = Math.max(0, Math.min(7, Number.isFinite(flexVal) ? flexVal : 0));
      if (baseNights >= 1) {
        effectiveMinNights = Math.max(1, baseNights - 2 * clampedFlex);
        effectiveMaxNights = Math.min(45, Math.max(effectiveMinNights, baseNights + 2 * clampedFlex));
      } else {
        effectiveMinNights = 1;
        effectiveMaxNights = 7;
      }
    }

    const inlineChildren = ((state.profile && state.profile.children) || []).map((ch) => ({
      child_name: 'ילד/ה',
      birth_date: null,
      child_age_years: Number(ch.child_age_years ?? 6),
      passenger_Current_type: ch.passenger_Current_type || 'CHILD',
      framework_type: ch.framework_type || null,
      school_week_days: Number(ch.school_week_days || 5),
      holiday_extension_mode: ch.holiday_extension_mode || 'NITZANIM_FULL_WITH_JULY',
      treat_camp_as_vacation: ch.treat_camp_as_vacation !== false
    }));

    const payload = isOwSearch
      ? {
          date_selection_mode: 'SPECIFIC_DATES',
          search_direction: state.searchDirection,
          airline_selection_mode: 'EL_AL_ONLY',
          enabled_loyalty_programs: ['ELAL_MATMID'],
          matmid_points_balance: matmidBalanceVal,
          sort_by: state.sortBy || 'RECOMMENDED',
          ignore_points_budget: Boolean(state.ignorePointsBudget),
          inline_profile: {
            adults_count: Number((state.profile && state.profile.adults_count) || 2),
            matmid_points_balance: matmidBalanceVal,
            has_flycard: hasFlycardVal,
            flycard_tier: flycardTierVal,
            children: inlineChildren
          },
          destination_iatas: destCodes,
          specific_departure_date: depVal,
          specific_return_date: retVal || depVal,
          flex_days_plus_minus: 0,
          preferred_vacation_types: [],
          weather_filter_mode: weatherModeVal
        }
      : {
          date_selection_mode: state.dateSelectionMode,
          date_window_mode: isFlexRangeSearch ? 'FLEXIBLE_RANGE' : 'EXACT',
          search_direction: 'ROUND_TRIP',
          allow_one_way_fallback: !Boolean(state.tuesdayDealRoundTripOnly),
          airline_selection_mode: 'EL_AL_ONLY',
          enabled_loyalty_programs: ['ELAL_MATMID'],
          matmid_points_balance: matmidBalanceVal,
          sort_by: state.sortBy || 'RECOMMENDED',
          ignore_points_budget: Boolean(state.ignorePointsBudget),
          inline_profile: {
            adults_count: Number((state.profile && state.profile.adults_count) || 2),
            matmid_points_balance: matmidBalanceVal,
            has_flycard: hasFlycardVal,
            flycard_tier: flycardTierVal,
            children: inlineChildren
          },
          destination_iatas: destCodes,
          direct_holiday_code: effectiveHolidayCode,
          specific_departure_date: effectiveDepVal,
          specific_return_date: effectiveRetVal,
          flex_days_plus_minus: effectiveFlexVal,
          min_trip_nights: effectiveMinNights,
          max_trip_nights: effectiveMaxNights,
          max_bridge_days_shift: bridgeDays,
          preferred_vacation_types: state.selectedVacationTypes || [],
          weather_filter_mode: weatherModeVal
        };
    const activeCabins = normalizeSelectedCabins(state.selectedCabins);
    if (activeCabins.length > 0) {
      payload.preferred_cabins = activeCabins;
    }
    if (
      !isOwSearch &&
      !isWeekendSearch &&
      !isBestYearSearch &&
      effectiveHolidayCode !== 'BEST_YEAR_MAXIMIZER' &&
      effectiveHolidayCode !== 'WEEKEND_GETAWAY' &&
      yearVal !== undefined &&
      Number.isFinite(yearVal)
    ) {
      payload.direct_target_year = yearVal;
    }
    const isWpSearch = inlineChildren.length === 0;
    if (!isOwSearch && isWpSearch) {
      if (state.maxWorkdaysOffBudget !== null && Number.isFinite(state.maxWorkdaysOffBudget)) {
        payload.max_workdays_off = state.maxWorkdaysOffBudget;
      }
    }
    if (!isOwSearch && (isBestYearSearch || isWeekendSearch)) {
      payload.as_of_date = getAsOfOverrideIso() || refIso;
    }
    if (!isOwSearch && isWeekendSearch && state.weekendTimeframe) {
      payload.weekend_timeframe = state.weekendTimeframe;
    }

    state.validationErrorHe = null;
    state.validationErrorEn = null;
    state.workdaysBudgetExceeded = false;
    state.lastSearchDemandContext = null;

    const searchLoadingKind = isOwSearch
      ? 'ONE_WAY_SEARCH'
      : isBestYearSearch
        ? 'BEST_YEAR_MAXIMIZER'
        : isWeekendSearch
          ? 'WEEKEND_GETAWAY'
          : isFlexRangeSearch
            ? 'FLEXIBLE_RANGE'
            : state.dateSelectionMode === 'HOLIDAY_DIRECT_INTENT'
              ? 'HOLIDAY_PICKER'
              : 'SPECIFIC_DATES';
    beginSearchLoading(mySearchSeq, {
      kind: searchLoadingKind,
      hadPreviousResults
    });

    let searchSucceeded = false;
    try {
      const searchHeaders = isAutoLoad ? { 'X-Search-Trigger': 'autoload' } : undefined;
      const res = await apiSend(
        'POST',
        '/api/v1/vacations/search',
        payload,
        searchHeaders,
        controller ? { signal: controller.signal } : undefined
      );
      if (mySearchSeq !== latestSearchSeq) return false;
      applyPublicInventoryFreshness(res);
      state.lastSearchQuery = res.query || payload || null;
      state.lastSearchCalendarMode =
        res.calendar_mode || (inlineChildren.length === 0 ? 'WORKPLACE' : 'MOE');
      state.pointsBudgetFilteredCount = Number(res.points_budget_filtered_count || 0);
      state.flycardUnlockableCount = Number(res.flycard_unlockable_count || 0);
      state.activeHasFlycard = Boolean(
        res.active_has_flycard !== undefined ? res.active_has_flycard : hasFlycardVal
      );
      state.activeMatmidPointsBalance = Number(
        res.active_matmid_points_balance !== undefined
          ? res.active_matmid_points_balance
          : matmidBalanceVal
      );
      state.lastSearchProfile = {
        adults_count: payload.inline_profile.adults_count,
        matmid_points_balance: state.activeMatmidPointsBalance,
        has_flycard: state.activeHasFlycard,
        children: inlineChildren.map((c) => ({ ...c }))
      };
      state.proposals = res.proposals || [];
      if (!isAutoLoad && typeof window.bfMetaTrack === 'function') {
        window.bfMetaTrack('Search', {
          search_string:
            Array.isArray(destCodes) && destCodes.length > 0
              ? destCodes.slice(0, 8).join(',')
              : 'ALL',
          content_category: searchLoadingKind,
          num_items: state.proposals.length
        });
      }
      state.totalProposalsBeforeCap = Number(
        res.total_proposals_before_cap !== undefined && res.total_proposals_before_cap !== null
          ? res.total_proposals_before_cap
          : state.proposals.length
      );
      state.twoWayProposalsBeforeCap = Number(
        res.two_way_proposals_before_cap !== undefined && res.two_way_proposals_before_cap !== null
          ? res.two_way_proposals_before_cap
          : state.proposals.filter(
              (p) => resolveBonusDirectionInfo(p && p.itinerary).coverage === 'BOTH_DIRECTIONS'
            ).length
      );
      state.zeroBonusAlertSuggestion = res.zero_bonus_alert_suggestion || null;
      state.lastSearchDemandContext = res.demand_context || null;
      state.showAllProposals = false;
      state.workdaysBudgetExceeded = Boolean(res.workdays_budget_exceeded);
      state.statusMessageHe = res.status_message_he || null;
      state.statusMessageEn = res.status_message_en || null;
      state.weatherFallbackMessageHe = res.weather_fallback_message_he || null;
      searchSucceeded = true;
    } catch (err) {
      if (mySearchSeq !== latestSearchSeq) return false;
      if (err && err.name === 'AbortError') {
        finishSearchLoading(mySearchSeq);
        return false;
      }
      const detail = extractApiErrorDetail(err);
      const detailSuffixEn = detail && !/[\u0590-\u05FF]/.test(detail) ? ` (${detail})` : '';
      const detailSuffixHe = detail && /[\u0590-\u05FF]/.test(detail) ? ` (${detail})` : '';
      state.proposals = [];
      state.totalProposalsBeforeCap = 0;
      state.twoWayProposalsBeforeCap = 0;
      state.pointsBudgetFilteredCount = 0;
      state.flycardUnlockableCount = 0;
      state.lastSearchProfile = null;
      state.lastSearchDemandContext = null;
      state.showAllProposals = false;
      state.validationErrorHe = `נא לוודא שטווח התאריכים ומספר הלילות בטופס החיפוש תקינים ולנסות שוב.${detailSuffixHe}`;
      state.validationErrorEn = `Verify that the return date is on or after the departure date and the nights range is valid, then try again.${detailSuffixEn}`;
    }
    finishSearchLoading(mySearchSeq);
    renderProposals();
    syncSearchFiltersSummary();
    syncSearchDirtyState();
    if (window.FVP_M6 && typeof window.FVP_M6.onProposalsRendered === 'function') {
      window.FVP_M6.onProposalsRendered();
    }
    return searchSucceeded;
  }

  function bindEvents() {
    document.querySelectorAll('.mode-tab-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        setDateMode(btn.getAttribute('data-mode'));
      });
    });

    document.querySelectorAll('#controls-one-way-direction .ow-dir-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const dir = String(btn.getAttribute('data-ow-direction') || '').trim().toUpperCase();
        if (dir !== 'OUTBOUND_ONLY' && dir !== 'INBOUND_ONLY') return;
        state.searchDirection = dir;
        state.lastOneWayDirection = dir;
        syncOneWayDirectionButtons();
        persistOneWayUiState();
      });
    });

    document.querySelectorAll('#controls-date-window-mode .dw-mode-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const dwMode = String(btn.getAttribute('data-dw-mode') || '').trim().toUpperCase();
        if (dwMode !== 'EXACT' && dwMode !== 'FLEXIBLE_RANGE') return;
        setDateWindowMode(dwMode);
      });
    });

    const flexWindowTriggerBtn = document.getElementById('btn-flex-window-trigger');
    if (flexWindowTriggerBtn) {
      flexWindowTriggerBtn.addEventListener('click', (ev) => {
        ev.preventDefault();
        if (state.isDateRangePickerOpen) {
          closeDateRangePicker({ restoreFocus: false });
        } else {
          openDateRangePicker('flex');
        }
      });
    }

    const flexDurationPresetsEl = document.getElementById('flex-duration-presets');
    if (flexDurationPresetsEl) {
      flexDurationPresetsEl.addEventListener('click', (ev) => {
        const pill = ev.target && typeof ev.target.closest === 'function'
          ? ev.target.closest('.flex-dur-pill[data-flex-dur]')
          : null;
        if (!pill) return;
        setFlexDurationPreset(pill.getAttribute('data-flex-dur'));
      });
    }

    const btnFlexMinDec = document.getElementById('btn-flex-min-dec');
    const btnFlexMinInc = document.getElementById('btn-flex-min-inc');
    const btnFlexMaxDec = document.getElementById('btn-flex-max-dec');
    const btnFlexMaxInc = document.getElementById('btn-flex-max-inc');
    if (btnFlexMinDec) btnFlexMinDec.addEventListener('click', () => adjustFlexCustomNights('min', -1));
    if (btnFlexMinInc) btnFlexMinInc.addEventListener('click', () => adjustFlexCustomNights('min', 1));
    if (btnFlexMaxDec) btnFlexMaxDec.addEventListener('click', () => adjustFlexCustomNights('max', -1));
    if (btnFlexMaxInc) btnFlexMaxInc.addEventListener('click', () => adjustFlexCustomNights('max', 1));

    const smartPresetPillsEl = document.getElementById('smart-preset-pills');
    if (smartPresetPillsEl) {
      smartPresetPillsEl.addEventListener('click', (ev) => {
        const pill = ev.target && typeof ev.target.closest === 'function'
          ? ev.target.closest('.smart-preset-pill[data-smart-preset]')
          : null;
        if (!pill) return;
        setSmartPreset(pill.getAttribute('data-smart-preset'));
      });
    }

    const weekendFlexPillsEl = document.getElementById('weekend-flex-pills');
    if (weekendFlexPillsEl) {
      weekendFlexPillsEl.addEventListener('click', (ev) => {
        const pill = ev.target && typeof ev.target.closest === 'function'
          ? ev.target.closest('.weekend-flex-pill[data-weekend-flex]')
          : null;
        if (!pill) return;
        setWeekendFlexDays(pill.getAttribute('data-weekend-flex'));
      });
    }

    const weekendTfPillsEl = document.getElementById('weekend-timeframe-pills');
    if (weekendTfPillsEl) {
      weekendTfPillsEl.addEventListener('click', (ev) => {
        const pill = ev.target && typeof ev.target.closest === 'function'
          ? ev.target.closest('.weekend-timeframe-pill[data-weekend-timeframe]')
          : null;
        if (!pill) return;
        setWeekendTimeframe(pill.getAttribute('data-weekend-timeframe'));
      });
    }

    const btnDestToggle = document.getElementById('btn-dest-picker-toggle');
    if (btnDestToggle) {
      btnDestToggle.addEventListener('click', () => {
        setDestPickerOpen(!state.isDestPickerOpen);
      });
    }

    const inputDestFilterEl = document.getElementById('input-dest-filter');
    if (inputDestFilterEl) {
      inputDestFilterEl.addEventListener('input', () => {
        state.destFilterQuery = inputDestFilterEl.value || '';
        renderDestinationMultiSelect();
      });
    }

    const btnDestReset = document.getElementById('btn-dest-popover-reset');
    if (btnDestReset) {
      btnDestReset.addEventListener('click', () => {
        state.selectedDestinations = [];
        state.destFilterQuery = '';
        if (inputDestFilterEl) inputDestFilterEl.value = '';
        syncNativeSelectFromDestState();
        renderDestinationMultiSelect();
        syncSearchDirtyState();
      });
    }

    const btnDestDone = document.getElementById('btn-dest-popover-done');
    if (btnDestDone) {
      btnDestDone.addEventListener('click', () => {
        setDestPickerOpen(false);
        syncSearchDirtyState();
      });
    }

    const selectDestNative = document.getElementById('select-destination');
    if (selectDestNative) {
      selectDestNative.addEventListener('change', () => {
        syncDestStateFromNativeSelect();
        renderDestinationMultiSelect();
        syncSearchDirtyState();
      });
    }

    const selectHolidayEl = document.getElementById('select-direct-holiday');
    if (selectHolidayEl) {
      selectHolidayEl.addEventListener('change', () => {
        const chosenCode = String(selectHolidayEl.value || '').trim().toUpperCase();
        if (chosenCode === 'BEST_YEAR_MAXIMIZER') {
          state.smartPreset = 'BEST_YEAR_MAXIMIZER';
        } else if (chosenCode === 'WEEKEND_GETAWAY') {
          state.smartPreset = 'WEEKEND_GETAWAY';
        } else {
          state.smartPreset = 'HOLIDAY_PICKER';
        }
        state.userSelectedHoliday = true;
        state.userEditedMinNights = false;
        state.userEditedMaxNights = false;
        const opt = selectHolidayEl.selectedOptions && selectHolidayEl.selectedOptions[0];
        const days = opt && opt.dataset ? Number(opt.dataset.days || 7) : 7;
        const recDays =
          opt && opt.dataset && opt.dataset.recDays ? Number(opt.dataset.recDays) : days;
        const recMin =
          opt && opt.dataset && opt.dataset.recMinNights ? Number(opt.dataset.recMinNights) : undefined;
        const recMax =
          opt && opt.dataset && opt.dataset.recMaxNights ? Number(opt.dataset.recMaxNights) : undefined;
        const calMode =
          (opt && opt.dataset && opt.dataset.calendarMode) ||
          (isWorkplaceModeProfile(state.profile) ? 'WORKPLACE' : 'MOE');
        applyHolidayDurationDefault(
          {
            holidayCode: selectHolidayEl.value,
            holidayDays: days,
            recommendedTripDays: recDays,
            recommendedMinNights: recMin,
            recommendedMaxNights: recMax,
            calendarMode: calMode
          },
          { forceBoth: true }
        );
        syncSmartSearchUi();
        syncSearchDirtyState();
      });
    }

    const budgetPresetsWrap = document.getElementById('workday-budget-presets');
    if (budgetPresetsWrap) {
      budgetPresetsWrap.addEventListener('click', (ev) => {
        const pill =
          ev.target && typeof ev.target.closest === 'function'
            ? ev.target.closest('.budget-preset-pill')
            : null;
        if (!pill) return;
        const presetVal = pill.getAttribute('data-budget-preset');
        setWorkdaysBudgetValue(presetVal === '' ? null : presetVal, false);
      });
    }

    const dateFlexPresetsWrap = document.getElementById('date-flex-presets');
    if (dateFlexPresetsWrap) {
      dateFlexPresetsWrap.addEventListener('click', (ev) => {
        const pill =
          ev.target && typeof ev.target.closest === 'function'
            ? ev.target.closest('[data-flex-preset]')
            : null;
        if (!pill) return;
        const val = pill.getAttribute('data-flex-preset');
        const flexEl = document.getElementById('input-flex-days');
        if (flexEl && val !== null) {
          flexEl.value = val;
        }
        syncDateFlexPresetsUi();
        syncSearchFiltersSummary();
        syncSearchDirtyState();
      });
    }

    const inputFlexDaysEl = document.getElementById('input-flex-days');
    if (inputFlexDaysEl) {
      const onFlexDaysEdited = () => {
        syncDateFlexPresetsUi();
        syncSearchFiltersSummary();
      };
      inputFlexDaysEl.addEventListener('input', onFlexDaysEdited);
      inputFlexDaysEl.addEventListener('change', onFlexDaysEdited);
    }

    const durationPresetsWrap = document.getElementById('duration-presets');
    if (durationPresetsWrap) {
      durationPresetsWrap.addEventListener('click', (ev) => {
        const pill =
          ev.target && typeof ev.target.closest === 'function'
            ? ev.target.closest('[data-duration-preset]')
            : null;
        if (!pill) return;
        const minN = pill.getAttribute('data-min-nights');
        const maxN = pill.getAttribute('data-max-nights');
        const minEl = document.getElementById('input-min-nights');
        const maxEl = document.getElementById('input-max-nights');
        if (minEl && minN) minEl.value = minN;
        if (maxEl && maxN) maxEl.value = maxN;
        state.userEditedMinNights = true;
        state.userEditedMaxNights = true;
        syncDurationPresetsUi();
        syncSearchFiltersSummary();
        syncSearchDirtyState();
      });
    }

    const inputMaxWorkdaysEl = document.getElementById('input-max-workdays-off');
    if (inputMaxWorkdaysEl) {
      inputMaxWorkdaysEl.addEventListener('input', () => {
        const raw = String(inputMaxWorkdaysEl.value || '').trim();
        if (raw === '') {
          setWorkdaysBudgetValue(null, false);
        } else {
          const parsed = Number(raw);
          if (Number.isFinite(parsed) && parsed >= 0 && parsed <= 45) {
            state.maxWorkdaysOffBudget = parsed;
            syncWorkdaysBudgetUi();
            syncSearchFiltersSummary();
          }
        }
      });
      inputMaxWorkdaysEl.addEventListener('change', () => {
        const raw = String(inputMaxWorkdaysEl.value || '').trim();
        setWorkdaysBudgetValue(raw === '' ? null : raw, false);
      });
    }

    const btnClearBudget = document.getElementById('btn-clear-workdays-budget');
    if (btnClearBudget) {
      btnClearBudget.addEventListener('click', () => {
        setWorkdaysBudgetValue(null, false);
      });
    }

    const inputMaxNightsEl = document.getElementById('input-max-nights');
    if (inputMaxNightsEl) {
      const markMaxEdited = () => {
        state.userEditedMaxNights = true;
        syncDurationPresetsUi();
        syncSearchFiltersSummary();
      };
      inputMaxNightsEl.addEventListener('input', markMaxEdited);
      inputMaxNightsEl.addEventListener('change', markMaxEdited);
    }

    const inputMinNightsEl = document.getElementById('input-min-nights');
    if (inputMinNightsEl) {
      const markMinEdited = () => {
        state.userEditedMinNights = true;
        syncDurationPresetsUi();
        syncSearchFiltersSummary();
      };
      inputMinNightsEl.addEventListener('input', markMinEdited);
      inputMinNightsEl.addEventListener('change', markMinEdited);
    }

    const inputBridgeDaysEl = document.getElementById('input-bridge-days');
    if (inputBridgeDaysEl) {
      const onBridgeDaysEdited = () => {
        syncSearchDirtyState();
      };
      inputBridgeDaysEl.addEventListener('input', onBridgeDaysEdited);
      inputBridgeDaysEl.addEventListener('change', onBridgeDaysEdited);
    }

    const btnToggleFilters = document.getElementById('btn-toggle-search-filters');
    if (btnToggleFilters) {
      btnToggleFilters.addEventListener('click', () => {
        setSearchFiltersOpen(!state.isSearchFiltersOpen);
      });
    }

    const btnCloseSearchFilters = document.getElementById('btn-close-search-filters');
    if (btnCloseSearchFilters) {
      btnCloseSearchFilters.addEventListener('click', () => {
        setSearchFiltersOpen(false, { restoreFocus: true });
      });
    }

    const searchFiltersBackdrop = document.getElementById('search-filters-backdrop');
    if (searchFiltersBackdrop) {
      searchFiltersBackdrop.addEventListener('click', () => {
        setSearchFiltersOpen(false, { restoreFocus: true });
      });
    }

    const btnApplySearchFilters = document.getElementById('btn-apply-search-filters');
    if (btnApplySearchFilters) {
      btnApplySearchFilters.addEventListener('click', async () => {
        setSearchFiltersOpen(false);
        if (typeof window !== 'undefined' && window.innerWidth < 1024) {
          setMobileActiveTab('results');
        }
        const ok = await runVacationSearch();
        if (ok && window.FVP_M6 && typeof window.FVP_M6.showToast === 'function') {
          const isHe = state.locale === 'he';
          window.FVP_M6.showToast(
            isHe ? '✓ הסינון הוחל והתוצאות עודכנו' : '✓ Filters applied and results updated',
            false
          );
        }
      });
    }

    const inputDepDateEl = document.getElementById('input-dep-date');
    const inputRetDateEl = document.getElementById('input-ret-date');
    const depTriggerBtn = document.getElementById('btn-dep-date-trigger');
    const retTriggerBtn = document.getElementById('btn-ret-date-trigger');
    const owTriggerBtn = document.getElementById('btn-ow-date-window-trigger');
    const dateRangePopoverEl = document.getElementById('date-range-popover');

    if (inputDepDateEl) {
      inputDepDateEl.addEventListener('change', () => {
        state.userEditedManualDates = true;
        if (!state.isDateRangePickerOpen && inputRetDateEl && inputDepDateEl.value) {
          if (isOneWaySearchMode()) {
            if (!inputRetDateEl.value || inputRetDateEl.value < inputDepDateEl.value) {
              inputRetDateEl.value = inputDepDateEl.value;
            } else if (
              drpIsIso(inputDepDateEl.value) &&
              drpIsIso(inputRetDateEl.value) &&
              drpDiffDays(inputDepDateEl.value, inputRetDateEl.value) + 1 > MAX_ONE_WAY_WINDOW_DAYS
            ) {
              inputRetDateEl.value = addDaysIso(inputDepDateEl.value, MAX_ONE_WAY_WINDOW_DAYS - 1);
            }
          } else if (!inputRetDateEl.value || inputRetDateEl.value <= inputDepDateEl.value) {
            inputRetDateEl.value = addDaysIso(inputDepDateEl.value, 7);
          }
        }
        if (isOneWaySearchMode() && drpIsIso(inputDepDateEl.value)) {
          const curRet =
            inputRetDateEl && drpIsIso(inputRetDateEl.value) && inputRetDateEl.value >= inputDepDateEl.value
              ? inputRetDateEl.value
              : inputDepDateEl.value;
          const curTarget =
            drpIsIso(state.oneWayTargetDate) &&
            state.oneWayTargetDate >= inputDepDateEl.value &&
            state.oneWayTargetDate <= curRet
              ? state.oneWayTargetDate
              : addDaysIso(inputDepDateEl.value, Math.floor(drpDiffDays(inputDepDateEl.value, curRet) / 2));
          state.oneWayTargetDate = curTarget;
          state.savedOneWayDates = {
            target: curTarget,
            flex: normalizeOneWayFlexDays(state.oneWayFlexDays),
            dep: inputDepDateEl.value,
            ret: curRet
          };
          persistOneWayUiState();
        }
        syncDateRangeTriggers();
      });
      inputDepDateEl.addEventListener('input', () => {
        state.userEditedManualDates = true;
        if (isOneWaySearchMode() && drpIsIso(inputDepDateEl.value)) {
          const curRet =
            inputRetDateEl && drpIsIso(inputRetDateEl.value) && inputRetDateEl.value >= inputDepDateEl.value
              ? inputRetDateEl.value
              : inputDepDateEl.value;
          const curTarget =
            drpIsIso(state.oneWayTargetDate) &&
            state.oneWayTargetDate >= inputDepDateEl.value &&
            state.oneWayTargetDate <= curRet
              ? state.oneWayTargetDate
              : addDaysIso(inputDepDateEl.value, Math.floor(drpDiffDays(inputDepDateEl.value, curRet) / 2));
          state.oneWayTargetDate = curTarget;
          state.savedOneWayDates = {
            target: curTarget,
            flex: normalizeOneWayFlexDays(state.oneWayFlexDays),
            dep: inputDepDateEl.value,
            ret: curRet
          };
          persistOneWayUiState();
        }
        syncDateRangeTriggers();
      });
    }
    if (inputRetDateEl) {
      const markRetEdited = () => {
        state.userEditedManualDates = true;
        if (isOneWaySearchMode() && inputDepDateEl && drpIsIso(inputDepDateEl.value)) {
          const curRet =
            drpIsIso(inputRetDateEl.value) && inputRetDateEl.value >= inputDepDateEl.value
              ? inputRetDateEl.value
              : inputDepDateEl.value;
          const curTarget =
            drpIsIso(state.oneWayTargetDate) &&
            state.oneWayTargetDate >= inputDepDateEl.value &&
            state.oneWayTargetDate <= curRet
              ? state.oneWayTargetDate
              : addDaysIso(inputDepDateEl.value, Math.floor(drpDiffDays(inputDepDateEl.value, curRet) / 2));
          state.oneWayTargetDate = curTarget;
          state.savedOneWayDates = {
            target: curTarget,
            flex: normalizeOneWayFlexDays(state.oneWayFlexDays),
            dep: inputDepDateEl.value,
            ret: curRet
          };
          persistOneWayUiState();
        }
        syncDateRangeTriggers();
      };
      inputRetDateEl.addEventListener('change', markRetEdited);
      inputRetDateEl.addEventListener('input', markRetEdited);
    }

    if (owTriggerBtn) {
      owTriggerBtn.addEventListener('click', (ev) => {
        ev.preventDefault();
        if (state.isDateRangePickerOpen) {
          closeDateRangePicker({ restoreFocus: false });
        } else {
          openDateRangePicker('dep');
        }
      });
    }

    const owFlexPillsEl = document.getElementById('ow-flex-pills');
    if (owFlexPillsEl) {
      owFlexPillsEl.addEventListener('click', (ev) => {
        const pill = ev.target.closest('.ow-flex-pill[data-ow-flex]');
        if (!pill) return;
        const nextFlex = normalizeOneWayFlexDays(pill.getAttribute('data-ow-flex'));
        const depEl = document.getElementById('input-dep-date');
        const retEl = document.getElementById('input-ret-date');
        const curTarget =
          (drpIsIso(state.oneWayTargetDate) && state.oneWayTargetDate) ||
          (depEl && retEl && drpIsIso(depEl.value) && drpIsIso(retEl.value) && retEl.value >= depEl.value
            ? addDaysIso(depEl.value, Math.floor(drpDiffDays(depEl.value, retEl.value) / 2))
            : (depEl && drpIsIso(depEl.value) ? depEl.value : addDaysIso(drpGetTodayIso(), 21)));
        const applied = applyOneWayTargetAndFlex(curTarget, nextFlex, {
          fireEvents: true,
          markEdited: true
        });
        if (state.isDateRangePickerOpen && isOneWaySearchMode()) {
          state.dateRangeDraftDep = applied.dep;
          state.dateRangeDraftRet = applied.ret;
          renderDateRangePopover();
        }
      });
    }

    if (depTriggerBtn) {
      depTriggerBtn.addEventListener('click', (ev) => {
        ev.preventDefault();
        if (state.isDateRangePickerOpen && state.dateRangeActiveField === 'dep') {
          closeDateRangePicker({ restoreFocus: false });
        } else {
          openDateRangePicker('dep');
        }
      });
    }
    if (retTriggerBtn) {
      retTriggerBtn.addEventListener('click', (ev) => {
        ev.preventDefault();
        if (state.isDateRangePickerOpen && state.dateRangeActiveField === 'ret') {
          closeDateRangePicker({ restoreFocus: false });
        } else {
          openDateRangePicker('ret');
        }
      });
    }
    document.querySelectorAll('#controls-specific-dates label[for="input-dep-date"], #controls-specific-dates label[for="input-ret-date"]').forEach((lbl) => {
      lbl.addEventListener('click', (ev) => {
        ev.preventDefault();
        const forId = lbl.getAttribute('for');
        openDateRangePicker(forId === 'input-ret-date' ? 'ret' : 'dep');
      });
    });

    if (dateRangePopoverEl) {
      dateRangePopoverEl.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const navBtn = ev.target.closest('[data-drp-nav]');
        if (navBtn && !navBtn.disabled) {
          const dir = navBtn.getAttribute('data-drp-nav');
          const delta = dir === 'prev' ? -1 : 1;
          let m = (state.dateRangeViewMonth || 0) + delta;
          let y = state.dateRangeViewYear || 2026;
          if (m < 0) { m = 11; y -= 1; }
          if (m > 11) { m = 0; y += 1; }
          state.dateRangeViewYear = y;
          state.dateRangeViewMonth = m;
          state.dateRangeHoverIso = null;
          renderDateRangePopover();
          return;
        }
        if (ev.target.closest('[data-drp-close]')) {
          closeDateRangePicker({ restoreFocus: true, focusField: state.dateRangeActiveField });
          return;
        }
        const granBtn = ev.target.closest('[data-drp-flex-gran]');
        if (granBtn && isFlexibleRangeMode()) {
          const nextGran = String(granBtn.getAttribute('data-drp-flex-gran') || '').toUpperCase();
          state.flexWindowGranularity = nextGran === 'EXACT_DATES' ? 'EXACT_DATES' : 'MONTHS';
          state.dateRangeActiveField = 'dep';
          state.dateRangeHoverIso = null;
          renderDateRangePopover();
          return;
        }
        const monthPill = ev.target.closest('[data-drp-month-ym]');
        if (monthPill && isFlexibleRangeMode()) {
          const ym = String(monthPill.getAttribute('data-drp-month-ym') || '').trim();
          const parsed = parseYmStr(ym);
          if (!parsed) return;
          if (!state.flexMonthPickAnchor || ym < state.flexMonthPickAnchor) {
            const bounds = getMonthBoundsIso(parsed.year, parsed.month0, true);
            state.flexMonthPickAnchor = ym;
            state.dateRangeDraftDep = bounds.start;
            state.dateRangeDraftRet = bounds.end;
            state.flexWindowStart = bounds.start;
            state.flexWindowEnd = bounds.end;
            state.flexPopoverNoticeHe = '';
            state.flexPopoverNoticeEn = '';
          } else {
            const anchorParsed = parseYmStr(state.flexMonthPickAnchor);
            const startBounds = anchorParsed
              ? getMonthBoundsIso(anchorParsed.year, anchorParsed.month0, true)
              : getMonthBoundsIso(parsed.year, parsed.month0, true);
            const endBounds = getMonthBoundsIso(parsed.year, parsed.month0, false);
            let finalEnd = endBounds.end;
            if (drpDiffDays(startBounds.start, finalEnd) + 1 > MAX_FLEXIBLE_RANGE_DAYS) {
              finalEnd = addDaysIso(startBounds.start, MAX_FLEXIBLE_RANGE_DAYS - 1);
              state.flexPopoverNoticeHe =
                'הטווח המרבי לחיפוש גמיש הוא 185 ימים (כ־6 חודשים) — הטווח כווץ אוטומטית.';
              state.flexPopoverNoticeEn =
                'Maximum flexible range is 185 days (~6 months) — range was automatically capped.';
            } else {
              state.flexPopoverNoticeHe = '';
              state.flexPopoverNoticeEn = '';
            }
            state.dateRangeDraftDep = startBounds.start;
            state.dateRangeDraftRet = finalEnd;
            state.flexWindowStart = startBounds.start;
            state.flexWindowEnd = finalEnd;
            state.flexMonthPickAnchor = null;
          }
          clampFlexNightsToWindow();
          renderDateRangePopover();
          syncSearchDirtyState();
          return;
        }
        const dayBtn = ev.target.closest('button[data-drp-iso]');
        if (!dayBtn || dayBtn.disabled) return;
        const iso = dayBtn.getAttribute('data-drp-iso');
        if (!drpIsIso(iso)) return;

        if (isFlexibleRangeMode()) {
          if (state.dateRangeActiveField === 'dep' || !state.dateRangeDraftDep || iso < state.dateRangeDraftDep) {
            state.dateRangeDraftDep = iso;
            state.dateRangeDraftRet = null;
            state.dateRangeActiveField = 'ret';
            state.dateRangeHoverIso = null;
            state.flexPopoverNoticeHe = '';
            state.flexPopoverNoticeEn = '';
            renderDateRangePopover();
            return;
          }
          if (iso === state.dateRangeDraftDep) return;
          let endIso = iso;
          if (drpDiffDays(state.dateRangeDraftDep, endIso) + 1 > MAX_FLEXIBLE_RANGE_DAYS) {
            endIso = addDaysIso(state.dateRangeDraftDep, MAX_FLEXIBLE_RANGE_DAYS - 1);
            state.flexPopoverNoticeHe =
              'הטווח המרבי לחיפוש גמיש הוא 185 ימים (כ־6 חודשים) — הטווח כווץ אוטומטית.';
            state.flexPopoverNoticeEn =
              'Maximum flexible range is 185 days (~6 months) — range was automatically capped.';
          } else {
            state.flexPopoverNoticeHe = '';
            state.flexPopoverNoticeEn = '';
          }
          state.dateRangeDraftRet = endIso;
          state.flexWindowStart = state.dateRangeDraftDep;
          state.flexWindowEnd = endIso;
          state.dateRangeActiveField = 'dep';
          clampFlexNightsToWindow();
          renderDateRangePopover();
          syncSearchDirtyState();
          return;
        }

        if (isOneWaySearchMode()) {
          const applied = applyOneWayTargetAndFlex(iso, state.oneWayFlexDays, {
            fireEvents: true,
            markEdited: true
          });
          state.dateRangeDraftDep = applied.dep;
          state.dateRangeDraftRet = applied.ret;
          closeDateRangePicker({ restoreFocus: true, focusField: 'dep' });
          return;
        }

        if (state.dateRangeActiveField === 'dep') {
          state.dateRangeDraftDep = iso;
          // Clear draft return so user picks a fresh return with Departure clearly marked
          state.dateRangeDraftRet = null;
          if (inputDepDateEl) {
            inputDepDateEl.value = iso;
            state.userEditedManualDates = true;
            inputDepDateEl.dispatchEvent(new Event('input', { bubbles: true }));
            inputDepDateEl.dispatchEvent(new Event('change', { bubbles: true }));
          }
          // Auto-advance immediately to Return picker!
          state.dateRangeActiveField = 'ret';
          state.dateRangeHoverIso = null;
          renderDateRangePopover();
        } else {
          if (!state.dateRangeDraftDep || iso < state.dateRangeDraftDep) {
            state.dateRangeDraftDep = iso;
            state.dateRangeDraftRet = null;
            if (inputDepDateEl) {
              inputDepDateEl.value = iso;
              state.userEditedManualDates = true;
              inputDepDateEl.dispatchEvent(new Event('input', { bubbles: true }));
              inputDepDateEl.dispatchEvent(new Event('change', { bubbles: true }));
            }
            state.dateRangeActiveField = 'ret';
            state.dateRangeHoverIso = null;
            renderDateRangePopover();
          } else if (iso === state.dateRangeDraftDep) {
            return;
          } else {
            state.dateRangeDraftRet = iso;
            if (inputRetDateEl) {
              inputRetDateEl.value = iso;
              state.userEditedManualDates = true;
              inputRetDateEl.dispatchEvent(new Event('input', { bubbles: true }));
              inputRetDateEl.dispatchEvent(new Event('change', { bubbles: true }));
            }
            closeDateRangePicker({ restoreFocus: true, focusField: 'ret' });
          }
        }
      });

      dateRangePopoverEl.addEventListener('mouseover', (ev) => {
        if (!state.isDateRangePickerOpen) return;
        const dayBtn = ev.target.closest('button[data-drp-iso]');
        if (!dayBtn || dayBtn.disabled) return;
        const iso = dayBtn.getAttribute('data-drp-iso');
        if (isOneWaySearchMode()) {
          const nextHover = drpIsIso(iso) ? iso : null;
          if (nextHover !== state.dateRangeHoverIso) {
            state.dateRangeHoverIso = nextHover;
            updateDateRangeHoverUi();
          }
          return;
        }
        if (state.dateRangeActiveField !== 'ret' || !state.dateRangeDraftDep) {
          return;
        }
        const nextHover =
          drpIsIso(iso) && iso > state.dateRangeDraftDep ? iso : null;
        if (nextHover !== state.dateRangeHoverIso) {
          state.dateRangeHoverIso = nextHover;
          updateDateRangeHoverUi();
        }
      });

      dateRangePopoverEl.addEventListener('mouseleave', () => {
        if (state.isDateRangePickerOpen && state.dateRangeHoverIso) {
          state.dateRangeHoverIso = null;
          updateDateRangeHoverUi();
        }
      });
    }

    window.addEventListener('resize', () => {
      if (!state.isDateRangePickerOpen) return;
      const nowWide = drpIsDesktopWide();
      if (nowWide !== state.dateRangeLastWide) {
        renderDateRangePopover();
      } else {
        positionDateRangePopover();
      }
    });

    window.addEventListener(
      'scroll',
      () => {
        if (state.isDateRangePickerOpen) {
          positionDateRangePopover();
        }
      },
      { passive: true }
    );

    syncDateRangeTriggers();

    document.querySelectorAll('[data-vacation-type]').forEach((pillBtn) => {
      pillBtn.addEventListener('click', () => {
        const vt = pillBtn.getAttribute('data-vacation-type');
        if (!vt || vt === 'ANY') {
          state.selectedVacationTypes = [];
        } else {
          const cur = new Set(state.selectedVacationTypes || []);
          cur.delete('ANY');
          if (cur.has(vt)) {
            cur.delete(vt);
          } else {
            cur.add(vt);
          }
          state.selectedVacationTypes = Array.from(cur);
        }
        syncVacationTypePills();
        syncSearchFiltersSummary();
        syncSearchDirtyState();
      });
    });

    document.querySelectorAll('#cabin-filter-selector [data-cabin]').forEach((pillBtn) => {
      pillBtn.addEventListener('click', () => {
        const cab = String(pillBtn.getAttribute('data-cabin') || '').trim().toUpperCase();
        if (!cab || cab === 'ANY') {
          state.selectedCabins = [];
        } else if (CANONICAL_CABINS.includes(cab)) {
          const cur = new Set(normalizeSelectedCabins(state.selectedCabins));
          if (cur.has(cab)) {
            cur.delete(cab);
          } else {
            cur.add(cab);
          }
          state.selectedCabins = normalizeSelectedCabins(Array.from(cur));
        }
        syncCabinPills();
        syncSearchFiltersSummary();
        syncSearchDirtyState();
      });
    });

    const btnRunSearch = document.getElementById('btn-run-search');
    if (btnRunSearch) {
      btnRunSearch.addEventListener('click', async () => {
        if (state.isDateRangePickerOpen) {
          closeDateRangePicker({ restoreFocus: false });
        }
        setAuthPopoverOpen(false, { restoreFocus: false });
        setDesktopMenuOpen(false);
        setMobileMoreOpen(false);
        setSearchFiltersOpen(false);
        setProfileSheetOpen(false, { restoreFocus: false });
        setCalendarVisibility(false, { restoreFocus: false });
        if (typeof window !== 'undefined' && window.innerWidth < 1024) {
          setMobileActiveTab('results');
        }
        const keepTuesdayRoundTrip = canPreserveTuesdayRoundTripSearch();
        await runVacationSearch(keepTuesdayRoundTrip ? { preserveTuesdayNotice: true } : undefined);
        if (typeof window !== 'undefined' && window.innerWidth >= 1024 && window.innerWidth < 1180) {
          const resultsZone = document.getElementById('zone-results');
          if (resultsZone) {
            resultsZone.scrollIntoView({ behavior: getScrollBehavior(), block: 'start' });
          }
        }
      });
    }

    function toggleAppLocale() {
      if (state.dir === 'rtl') {
        state.dir = 'ltr';
        state.locale = 'en';
        document.documentElement.setAttribute('dir', 'ltr');
        document.documentElement.setAttribute('lang', 'en');
      } else {
        state.dir = 'rtl';
        state.locale = 'he';
        document.documentElement.setAttribute('dir', 'rtl');
        document.documentElement.setAttribute('lang', 'he');
      }
      setDesktopMenuOpen(false);
      setMobileMoreOpen(false);
      applyLocaleStrings();
    }

    const btnHeaderLocale = document.getElementById('btn-header-locale');
    if (btnHeaderLocale) {
      btnHeaderLocale.addEventListener('click', () => {
        toggleAppLocale();
      });
    }

    const desktopMenuWrap = document.getElementById('desktop-menu-wrap');
    const btnDesktopMenu = document.getElementById('btn-desktop-menu');
    if (desktopMenuWrap) {
      const markPointerDown = () => {
        desktopMenuPointerDown = true;
      };
      const clearPointerDown = () => {
        desktopMenuPointerDown = false;
      };
      desktopMenuWrap.addEventListener('pointerdown', markPointerDown);
      desktopMenuWrap.addEventListener('mousedown', markPointerDown);
      document.addEventListener('pointerup', clearPointerDown);
      document.addEventListener('pointercancel', clearPointerDown);
      document.addEventListener('mouseup', clearPointerDown);
      document.addEventListener('keydown', (ev) => {
        if (ev.key === 'Tab') {
          desktopMenuPointerDown = false;
        }
      });
      desktopMenuWrap.addEventListener('mouseenter', () => {
        if (state.desktopMenuMode === 'closed') {
          setDesktopMenuMode('hover');
        }
      });
      desktopMenuWrap.addEventListener('mouseleave', () => {
        if (state.desktopMenuMode === 'hover') {
          setDesktopMenuMode('closed');
        }
      });
      desktopMenuWrap.addEventListener('focusin', () => {
        if (desktopMenuPointerDown || desktopMenuSuppressFocusOpen) return;
        if (state.desktopMenuMode === 'closed' || state.desktopMenuMode === 'hover') {
          setDesktopMenuMode('keyboard');
        }
      });
      desktopMenuWrap.addEventListener('focusout', (ev) => {
        if (desktopMenuPointerDown) return;
        const nextFocus = ev.relatedTarget;
        if (nextFocus && desktopMenuWrap.contains(nextFocus)) return;
        if (
          state.desktopMenuMode === 'keyboard' ||
          (state.desktopMenuMode === 'pinned' && nextFocus)
        ) {
          setDesktopMenuMode('closed');
        }
      });
    }
    if (btnDesktopMenu) {
      btnDesktopMenu.addEventListener('click', (ev) => {
        ev.stopPropagation();
        if (state.desktopMenuMode === 'pinned') {
          setDesktopMenuMode('closed', { restoreFocus: ev.detail === 0 });
        } else {
          setDesktopMenuMode('pinned');
        }
      });
      btnDesktopMenu.addEventListener('keydown', (ev) => {
        if (ev.key === 'ArrowDown') {
          ev.preventDefault();
          setDesktopMenuMode('keyboard');
          const firstItem = desktopMenuWrap && desktopMenuWrap.querySelector('.desktop-menu-item');
          if (firstItem && typeof firstItem.focus === 'function') {
            firstItem.focus();
          }
        }
      });
    }

    const btnMobileDockMore = document.getElementById('btn-mobile-dock-more');
    if (btnMobileDockMore) {
      btnMobileDockMore.addEventListener('click', () => {
        setMobileMoreOpen(!state.isMobileMoreOpen);
      });
    }

    const btnCloseMobileMore = document.getElementById('btn-close-mobile-more');
    if (btnCloseMobileMore) {
      btnCloseMobileMore.addEventListener('click', () => {
        setMobileMoreOpen(false, { restoreFocus: true });
      });
    }

    const mobileMoreBackdrop = document.getElementById('mobile-more-backdrop');
    if (mobileMoreBackdrop) {
      mobileMoreBackdrop.addEventListener('click', () => {
        setMobileMoreOpen(false);
      });
    }

    const btnMobileMoreCalendar = document.getElementById('btn-mobile-more-calendar');
    if (btnMobileMoreCalendar) {
      btnMobileMoreCalendar.addEventListener('click', () => {
        setMobileMoreOpen(false);
        setCalendarVisibility(true, { opener: btnMobileMoreCalendar });
      });
    }

    const profAdultsInput = document.getElementById('prof-adults-count');
    if (profAdultsInput) {
      const onAdultsChange = () => {
        if (state.profile) {
          state.profile.adults_count = Number(profAdultsInput.value || 2);
          state.profileDirty = true;
          renderProfileControls();
        }
      };
      profAdultsInput.addEventListener('input', onAdultsChange);
      profAdultsInput.addEventListener('change', onAdultsChange);
    }

    const btnOpenProfileSheet = document.getElementById('btn-open-profile-sheet');
    if (btnOpenProfileSheet) {
      btnOpenProfileSheet.addEventListener('click', (ev) => {
        ev.stopPropagation();
        setProfileSheetOpen(true, { focusMatmid: false, opener: btnOpenProfileSheet });
      });
    }

    const householdBar = document.getElementById('household-summary-bar');
    if (householdBar) {
      householdBar.addEventListener('click', () => {
        setProfileSheetOpen(true, { focusMatmid: false, opener: btnOpenProfileSheet || householdBar });
      });
    }

    const btnAdultsMinus = document.querySelector('.btn-stepper-adults-minus');
    const btnAdultsPlus = document.querySelector('.btn-stepper-adults-plus');
    const stepAdults = (delta) => {
      if (!state.profile) state.profile = createCleanGuestProfile();
      const nextVal = Math.max(1, Math.min(6, Number(state.profile.adults_count || 2) + delta));
      state.profile.adults_count = nextVal;
      state.profileDirty = true;
      renderProfileControls();
    };
    if (btnAdultsMinus) btnAdultsMinus.addEventListener('click', () => stepAdults(-1));
    if (btnAdultsPlus) btnAdultsPlus.addEventListener('click', () => stepAdults(1));

    const btnKidsMinus = document.querySelector('.btn-stepper-children-minus');
    const btnKidsPlus = document.querySelector('.btn-stepper-children-plus');
    if (btnKidsPlus) {
      btnKidsPlus.addEventListener('click', () => {
        if (!state.profile) state.profile = createCleanGuestProfile();
        if (!Array.isArray(state.profile.children)) state.profile.children = [];
        if (state.profile.children.length >= 6) return;
        const defaultAge = 7;
        state.profile.children.push({
          id: generateClientChildId(),
          child_name: 'ילד/ה',
          birth_date: null,
          child_age_years: defaultAge,
          passenger_Current_type: 'CHILD',
          framework_type: suggestFrameworkByAge(defaultAge),
          school_week_days: 5,
          holiday_extension_mode: 'NITZANIM_FULL_WITH_JULY',
          treat_camp_as_vacation: true,
          bagrut_blackout_dates: []
        });
        state.profileDirty = true;
        syncPlanningModeUi();
        renderProfileControls();
        refreshClientHolidaysOnProfileEdit();
        renderCalendarTable();
        renderWorkplaceCalendarTable();
      });
    }
    if (btnKidsMinus) {
      btnKidsMinus.addEventListener('click', () => {
        if (!state.profile || !Array.isArray(state.profile.children) || state.profile.children.length === 0) return;
        state.profile.children.pop();
        state.profileDirty = true;
        syncPlanningModeUi();
        renderProfileControls();
        refreshClientHolidaysOnProfileEdit();
        renderCalendarTable();
        renderWorkplaceCalendarTable();
      });
    }

    const btnCloseProfileSheet = document.getElementById('btn-close-profile-sheet');
    if (btnCloseProfileSheet) {
      btnCloseProfileSheet.addEventListener('click', () => {
        setProfileSheetOpen(false);
      });
    }

    const profileBackdrop = document.getElementById('profile-sheet-backdrop');
    if (profileBackdrop) {
      profileBackdrop.addEventListener('click', () => {
        setProfileSheetOpen(false);
      });
    }

    const btnProfileGmailUnlock = document.getElementById('btn-profile-gmail-unlock');
    if (btnProfileGmailUnlock) {
      btnProfileGmailUnlock.addEventListener('click', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        startGoogleSignIn({ activateFlycard: false, source: 'profile_personalize_card' });
      });
    }

    const flycardToggleEl = document.getElementById('profile-flycard-toggle');
    if (flycardToggleEl) {
      flycardToggleEl.addEventListener('click', (ev) => {
        if (!state.auth || !state.auth.authenticated) return;
        const optBtn = ev.target && typeof ev.target.closest === 'function'
          ? ev.target.closest('[data-flycard-choice]')
          : null;
        if (!optBtn || optBtn.disabled) return;
        if (!state.profile) state.profile = createCleanGuestProfile();
        const nextHasFc = optBtn.getAttribute('data-flycard-choice') === 'true';
        state.profile.has_flycard = nextHasFc;
        state.profile.flycard_tier = nextHasFc
          ? (String(state.profile.flycard_tier || '').trim().toUpperCase() &&
             String(state.profile.flycard_tier || '').trim().toUpperCase() !== 'NONE'
              ? String(state.profile.flycard_tier).trim().toUpperCase()
              : 'FLY_CARD')
          : 'NONE';
        state.ignorePointsBudget = false;
        state.profileDirty = true;
        renderProfileControls();
      });
    }

    const matmidPointsInputEl = document.getElementById('prof-matmid-points');
    if (matmidPointsInputEl) {
      const onPointsChange = () => {
        if (!state.auth || !state.auth.authenticated) return;
        syncHouseholdMatmidBalance(true);
        state.ignorePointsBudget = false;
        state.profileDirty = true;
        syncSearchDirtyState();
      };
      matmidPointsInputEl.addEventListener('input', onPointsChange);
      matmidPointsInputEl.addEventListener('change', onPointsChange);
    }

    const btnClearMatmidPoints = document.getElementById('btn-clear-matmid-points');
    if (btnClearMatmidPoints) {
      btnClearMatmidPoints.addEventListener('click', () => {
        if (!state.auth || !state.auth.authenticated) return;
        if (!state.profile) state.profile = createCleanGuestProfile();
        state.profile.matmid_points_balance = 0;
        const inp = document.getElementById('prof-matmid-points');
        if (inp) inp.value = '0';
        state.ignorePointsBudget = false;
        state.profileDirty = true;
        renderProfileControls();
      });
    }

    const sortBarEl = document.getElementById('results-sort-bar');
    if (sortBarEl) {
      sortBarEl.addEventListener('click', (ev) => {
        const sortBtn = ev.target && typeof ev.target.closest === 'function'
          ? ev.target.closest('[data-sort-by]')
          : null;
        if (!sortBtn) return;
        const nextSort = String(sortBtn.getAttribute('data-sort-by') || 'RECOMMENDED')
          .trim()
          .toUpperCase();
        const normalized = normalizeSortByValue(nextSort);
        if (normalized === state.sortBy) return;
        state.sortBy = normalized;
        renderResultsSortBar();
        runVacationSearch(canPreserveTuesdayRoundTripSearch() ? { preserveTuesdayNotice: true } : undefined);
      });
    }

    const btnApplyProfileSheet = document.getElementById('btn-apply-profile-sheet');
    if (btnApplyProfileSheet) {
      btnApplyProfileSheet.addEventListener('click', async () => {
        syncProfileStateFromDom();
        state.ignorePointsBudget = false;
        state.validationErrorHe = null;
        state.validationErrorEn = null;
        state.profileSaveErrorHe = null;
        state.profileSaveErrorEn = null;
        renderProfileSaveError();

        if (state.auth && state.auth.authenticated) {
          try {
            const nextHasFc = Boolean(state.profile && state.profile.has_flycard);
            const curTier = String((state.profile && state.profile.flycard_tier) || '')
              .trim()
              .toUpperCase();
            const nextTier = nextHasFc ? (curTier && curTier !== 'NONE' ? curTier : 'FLY_CARD') : 'NONE';
            const saveBody = {
              ...state.profile,
              has_flycard: nextHasFc,
              flycard_tier: nextTier,
              matmid_points_balance: Number((state.profile && state.profile.matmid_points_balance) || 0),
              notifications_enabled: Boolean(state.notificationsOptIn)
            };
            const saved = await apiSend('PUT', '/api/v1/profile', saveBody);
            saved.passenger_loyalty_wallets = [];
            state.profile = saved;
            state.profileDirty = false;
            const isWpSaved = isWorkplaceModeProfile(state.profile);
            state.saveFeedbackHe = isWpSaved
              ? '✓ הפרופיל נשמר בחשבון שלך.'
              : '✓ הפרופיל המשפחתי נשמר בחשבון שלך.';
            state.saveFeedbackEn = isWpSaved
              ? '✓ Profile saved to your account.'
              : '✓ Family profile saved to your account.';
          } catch (err) {
            if (err && err.status === 401) {
              await handleSignOut();
              return;
            }
            const detail = extractApiErrorDetail(err);
            const detailSuffixEn = detail && !/[\u0590-\u05FF]/.test(detail) ? ` (${detail})` : '';
            const detailSuffixHe = detail && /[\u0590-\u05FF]/.test(detail) ? ` (${detail})` : '';
            state.proposals = [];
            state.totalProposalsBeforeCap = 0;
            state.twoWayProposalsBeforeCap = 0;
            state.lastSearchProfile = null;
            state.showAllProposals = false;
            const isWpErr = isWorkplaceModeProfile(state.profile);
            state.validationErrorHe = isWpErr
              ? `לא ניתן לשמור את הפרופיל — בדקו שמספר המבוגרים (1–6) תקין.${detailSuffixHe}`
              : `לא ניתן לשמור את פרופיל המשפחה — בדקו שמספר המבוגרים (1–6) וגילאי הילדים (0–18) תקינים.${detailSuffixHe}`;
            state.validationErrorEn = isWpErr
              ? `Could not save profile — verify adults count (1–6).${detailSuffixEn}`
              : `Could not save family profile — verify adults count (1–6) and child ages (0–18).${detailSuffixEn}`;
            if (state.isProfileSheetOpen) {
              state.profileSaveErrorHe = state.validationErrorHe;
              state.profileSaveErrorEn = state.validationErrorEn;
              state.saveFeedbackHe = null;
              state.saveFeedbackEn = null;
              renderAuthControls();
            }
            renderProposals();
            return;
          }
        }

        syncPlanningModeUi();
        renderProfileControls();
        renderCalendarTable();
        renderWorkplaceCalendarTable();
        setProfileSheetOpen(false);
        if (typeof window !== 'undefined' && window.innerWidth < 1024) {
          setMobileActiveTab('results');
        }
        await refreshUpcomingHolidaysFromServer(!state.userEditedMaxNights);
        if (state.auth && state.auth.authenticated) {
          await loadCalendarForSchoolYear();
        }
        await runVacationSearch();
        if (typeof window !== 'undefined' && window.innerWidth >= 1024 && window.innerWidth < 1180) {
          const resultsZone = document.getElementById('zone-results');
          if (resultsZone) {
            resultsZone.scrollIntoView({ behavior: getScrollBehavior(), block: 'start' });
          }
        }
      });
    }

    function syncKpiTooltipDirection(cellEl) {
      if (!cellEl || !cellEl.classList || typeof window === 'undefined') {
        return;
      }
      const isBadge = cellEl.classList.contains('stub-ctos-badge');
      const isCellOrWeather =
        cellEl.classList.contains('kpi-cell') || cellEl.classList.contains('stub-weather-card');
      if (!isBadge && !isCellOrWeather) {
        return;
      }
      const positionTip = (allowHiddenProbe) => {
        const tip = cellEl.querySelector('.kpi-tooltip');
        if (!tip) return;
        tip.style.removeProperty('--kpi-tip-max-h');
        tip.style.setProperty('--kpi-tip-shift-x', '0px');
        if (isBadge) {
          tip.style.setProperty('--ctos-tip-shift-x', '0px');
        }

        let probeApplied = false;
        let prevDisplay = '';
        let prevVisibility = '';
        if (tip.getBoundingClientRect().height <= 0) {
          if (!allowHiddenProbe) return;
          prevDisplay = tip.style.display;
          prevVisibility = tip.style.visibility;
          tip.style.visibility = 'hidden';
          tip.style.display = 'flex';
          probeApplied = true;
        }

        const r = cellEl.getBoundingClientRect();
        const hdr = document.getElementById('app-header');
        let topFloor = hdr ? Math.max(0, hdr.getBoundingClientRect().bottom) : 56;
        const m6View = document.getElementById('m6-dedicated-view');
        if (m6View && !m6View.hidden) {
          const topbar = m6View.querySelector('.m6-workspace-topbar');
          if (topbar) {
            const tbRect = topbar.getBoundingClientRect();
            const tbStyle = window.getComputedStyle(topbar);
            if (
              tbRect.height > 0 &&
              tbStyle.display !== 'none' &&
              tbStyle.visibility !== 'hidden' &&
              tbRect.bottom > topFloor &&
              tbRect.bottom < r.top
            ) {
              topFloor = Math.max(topFloor, tbRect.bottom);
            }
          }
        }

        let bottomCeiling = window.innerHeight;
        const mobileDock = document.getElementById('mobile-thumb-dock');
        if (mobileDock) {
          const dockStyle = window.getComputedStyle(mobileDock);
          const dockRect = mobileDock.getBoundingClientRect();
          if (
            dockRect.height > 0 &&
            dockStyle.display !== 'none' &&
            dockStyle.visibility !== 'hidden' &&
            dockRect.top > topFloor &&
            dockRect.top < bottomCeiling
          ) {
            bottomCeiling = dockRect.top;
          }
        }

        const tipRect0 = tip.getBoundingClientRect();
        const tipH = Math.max(tip.scrollHeight || 0, tip.offsetHeight || 0, tipRect0.height || 0);
        const spaceAbove = Math.max(0, r.top - topFloor - 10);
        const spaceBelow = Math.max(0, bottomCeiling - r.bottom - 10);

        let chosenSpace = spaceAbove;
        if (isBadge) {
          const shouldOpenUp = spaceBelow < tipH + 4 && spaceAbove > spaceBelow;
          cellEl.classList.toggle('is-tooltip-up', shouldOpenUp);
          chosenSpace = shouldOpenUp ? spaceAbove : spaceBelow;
        } else {
          const shouldOpenDown = spaceAbove < tipH + 4 && spaceBelow >= spaceAbove;
          cellEl.classList.toggle('is-tooltip-down', shouldOpenDown);
          chosenSpace = shouldOpenDown ? spaceBelow : spaceAbove;
        }

        if (tipH > chosenSpace && chosenSpace > 0) {
          const clampedMaxH = Math.max(48, Math.floor(chosenSpace - 4));
          tip.style.setProperty('--kpi-tip-max-h', `${Math.min(clampedMaxH, Math.floor(chosenSpace))}px`);
        }

        const tr = tip.getBoundingClientRect();
        const pad = 8;
        const vw = window.innerWidth;
        if (tr.width > 0) {
          let shiftX = 0;
          if (tr.left < pad) {
            shiftX = Math.ceil(pad - tr.left);
          } else if (tr.right > vw - pad) {
            shiftX = -Math.ceil(tr.right - (vw - pad));
          }
          if (shiftX !== 0) {
            tip.style.setProperty('--kpi-tip-shift-x', `${shiftX}px`);
            if (isBadge) {
              tip.style.setProperty('--ctos-tip-shift-x', `${shiftX}px`);
            }
          }
        }

        if (probeApplied) {
          tip.style.display = prevDisplay;
          tip.style.visibility = prevVisibility;
        }
      };
      positionTip(true);
      requestAnimationFrame(() => positionTip(false));
    }

    function closeAllKpiTooltips(exceptCell) {
      document.querySelectorAll(KPI_TOOLTIP_HOST_SELECTOR).forEach((el) => {
        if (el !== exceptCell) {
          el.classList.remove('is-tooltip-open');
          el.classList.remove('is-tooltip-dismissed');
          syncKpiTooltipAriaExpanded(el, false);
        }
      });
      document.querySelectorAll('.stub-score-header.has-open-inline-kpi').forEach((hdrEl) => {
        if (!exceptCell || !hdrEl.contains(exceptCell)) {
          hdrEl.classList.remove('has-open-inline-kpi');
        }
      });
      document.querySelectorAll('.proposal-card.has-open-tooltip').forEach((cardEl) => {
        if (!exceptCell || !cardEl.contains(exceptCell)) {
          cardEl.classList.remove('has-open-tooltip');
        }
      });
      if (!exceptCell) {
        kpiTooltipOpenedScrollY = null;
      }
    }

    document.addEventListener('keydown', (ev) => {
      if (
        (ev.key === 'Enter' || ev.key === ' ' || ev.key === 'Spacebar') &&
        ev.target &&
        typeof ev.target.closest === 'function'
      ) {
        const badgeEl = ev.target.closest('.stub-ctos-badge');
        if (badgeEl) {
          ev.preventDefault();
          const willOpen =
            badgeEl.classList.contains('is-tooltip-dismissed') ||
            !badgeEl.classList.contains('is-tooltip-open');
          closeAllKpiTooltips(willOpen ? badgeEl : null);
          badgeEl.classList.toggle('is-tooltip-dismissed', !willOpen);
          badgeEl.classList.toggle('is-tooltip-open', willOpen);
          syncKpiTooltipAriaExpanded(badgeEl, willOpen);
          const parentScoreHdr = badgeEl.closest('.stub-score-header');
          if (parentScoreHdr) {
            parentScoreHdr.classList.toggle('has-open-inline-kpi', willOpen);
          }
          const parentCard = badgeEl.closest('.proposal-card');
          if (parentCard) {
            parentCard.classList.toggle('has-open-tooltip', willOpen);
          }
          kpiTooltipOpenedScrollY = willOpen ? window.scrollY : null;
          if (willOpen) {
            syncKpiTooltipDirection(badgeEl);
          }
          return;
        }
      }
      if (ev.key === 'Escape') {
        if (state.isTuesdayDealOpen) {
          closeTuesdayDealModal();
          return;
        }
        if (state.isSharePlanOpen) {
          closeSharePlanModal();
          return;
        }
        if (state.isBookingHandoffOpen) {
          closeBookingHandoffModal();
          return;
        }
        if (state.isDateRangePickerOpen) {
          closeDateRangePicker({ restoreFocus: true, focusField: state.dateRangeActiveField });
          return;
        }
        if (state.isDestPickerOpen) {
          setDestPickerOpen(false);
        }
        if (state.desktopMenuMode !== 'closed') {
          const desktopMenuWrapEl = document.getElementById('desktop-menu-wrap');
          const shouldRestoreFocus = Boolean(
            state.desktopMenuMode === 'pinned' ||
              state.desktopMenuMode === 'keyboard' ||
              (desktopMenuWrapEl && desktopMenuWrapEl.contains(document.activeElement))
          );
          setDesktopMenuMode('closed', { restoreFocus: shouldRestoreFocus });
        }
        if (state.isMobileMoreOpen) {
          setMobileMoreOpen(false, { restoreFocus: true });
        }
        if (state.isSearchFiltersOpen) {
          setSearchFiltersOpen(false, { restoreFocus: true });
        }
        if (state.isAuthPopoverOpen) {
          setAuthPopoverOpen(false);
        }
        if (state.isProfileSheetOpen) {
          setProfileSheetOpen(false);
        }
        if (state.isCalendarVisible) {
          setCalendarVisibility(false);
        }
        const openCardMoreWrap = document.querySelector('.card-more-wrap.is-open');
        if (openCardMoreWrap) {
          const triggerBtn = openCardMoreWrap.querySelector('.btn-card-more');
          const hadFocusInside = openCardMoreWrap.contains(document.activeElement);
          closeAllCardMoreMenus(null);
          if (hadFocusInside && triggerBtn) {
            triggerBtn.focus();
          }
          return;
        }
        closeAllKpiTooltips(null);
        if (
          document.activeElement &&
          typeof document.activeElement.closest === 'function' &&
          document.activeElement.closest(KPI_TOOLTIP_HOST_SELECTOR)
        ) {
          document.activeElement.blur();
        }
        document
          .querySelectorAll(
            '.stub-ctos-badge:hover, .stub-ctos-badge:focus-within, .kpi-cell:hover, .kpi-cell:focus-within, .stub-weather-card:hover, .stub-weather-card:focus-within'
          )
          .forEach((el) => {
            el.classList.add('is-tooltip-dismissed');
            el.classList.remove('is-tooltip-open');
            syncKpiTooltipAriaExpanded(el, false);
          });
        kpiTooltipOpenedScrollY = null;
      }
    });

    const btnCloseSharePlan = document.getElementById('btn-close-share-plan');
    if (btnCloseSharePlan) {
      btnCloseSharePlan.addEventListener('click', () => {
        closeSharePlanModal();
      });
    }

    const sharePlanBackdrop = document.getElementById('share-plan-backdrop');
    if (sharePlanBackdrop) {
      sharePlanBackdrop.addEventListener('click', () => {
        closeSharePlanModal();
      });
    }

    const btnTuesdayDeal = document.getElementById('btn-tuesday-deal');
    if (btnTuesdayDeal) {
      btnTuesdayDeal.addEventListener('click', () => {
        const info = getEffectiveTuesdayStatus();
        if (!info || !info.is_tuesday) return;
        openTuesdayDealModal({ opener: btnTuesdayDeal });
      });
    }

    const btnCloseTuesdayDeal = document.getElementById('btn-close-tuesday-deal');
    if (btnCloseTuesdayDeal) {
      btnCloseTuesdayDeal.addEventListener('click', () => {
        closeTuesdayDealModal();
      });
    }

    const tuesdayDealBackdrop = document.getElementById('tuesday-deal-backdrop');
    if (tuesdayDealBackdrop) {
      tuesdayDealBackdrop.addEventListener('click', () => {
        closeTuesdayDealModal();
      });
    }

    const tuesdayDealModalBody = document.getElementById('tuesday-deal-modal-body');
    if (tuesdayDealModalBody) {
      tuesdayDealModalBody.addEventListener('input', (ev) => {
        if (ev.target && ev.target.id === 'input-tuesday-paste') {
          state.tuesdayDealPasteDraft = String(ev.target.value || '');
        }
      });
      tuesdayDealModalBody.addEventListener('click', async (ev) => {
        const t = ev.target;
        if (!t || typeof t.closest !== 'function') return;

        const cabinTabBtn = t.closest('.tuesday-cabin-tab[data-tuesday-cabin-filter]');
        if (cabinTabBtn) {
          const nextFilter = String(cabinTabBtn.getAttribute('data-tuesday-cabin-filter') || 'ALL')
            .trim()
            .toUpperCase();
          state.tuesdayDealCabinFilter =
            nextFilter === 'ALL' || CANONICAL_CABINS.includes(nextFilter) ? nextFilter : 'ALL';
          renderTuesdayDealModalContent();
          return;
        }

        const chipBtn = t.closest('.tuesday-dest-chip[data-tuesday-iata]');
        if (chipBtn) {
          applyTuesdayDealToSearchForm({
            destinationIata: chipBtn.getAttribute('data-tuesday-iata'),
            destinationLabel: chipBtn.getAttribute('data-tuesday-label'),
            cabin: chipBtn.getAttribute('data-tuesday-cabin') || 'ECONOMY',
            periodStart: chipBtn.getAttribute('data-tuesday-start'),
            periodEnd: chipBtn.getAttribute('data-tuesday-end')
          });
          return;
        }

        if (t.closest('#btn-tuesday-refresh')) {
          if (!(state.auth && state.auth.authenticated && state.auth.isAdmin)) return;
          await loadTuesdayDealStatus({ forceFeedback: true });
          return;
        }

        if (t.closest('#btn-tuesday-paste-submit')) {
          if (!(state.auth && state.auth.authenticated && state.auth.isAdmin)) return;
          const pasteEl = document.getElementById('input-tuesday-paste');
          const rawVal = pasteEl ? pasteEl.value : state.tuesdayDealPasteDraft;
          await submitTuesdayDealPaste(rawVal);
        }
      });
    }

    const sharePlanBody = document.getElementById('share-plan-body');
    if (sharePlanBody) {
      sharePlanBody.addEventListener('click', async (ev) => {
        const t = ev.target;
        if (!t || typeof t.closest !== 'function') return;
        if (t.closest('#btn-share-google-signin')) {
          startGoogleSignIn();
          return;
        }
        if (t.closest('#btn-share-whatsapp') && state.sharePlanProposal) {
          await handleShareWhatsAppPdf();
          return;
        }
        if (t.closest('#btn-share-download-pdf') && state.sharePlanProposal) {
          handleDownloadSharePdf();
          return;
        }
      });

      sharePlanBody.addEventListener('input', (ev) => {
        const t = ev.target;
        if (!t) return;
        if (t.id === 'input-share-email-to') {
          state.sharePlanRecipientValue = String(t.value || '');
        } else if (t.id === 'input-share-email-note') {
          state.sharePlanNoteValue = String(t.value || '');
        }
      });

      sharePlanBody.addEventListener('submit', (ev) => {
        if (ev.target && ev.target.id === 'share-email-form') {
          ev.preventDefault();
          submitSharePlanEmail();
        }
      });
    }

    const btnCloseBookingHandoff = document.getElementById('btn-close-booking-handoff');
    if (btnCloseBookingHandoff) {
      btnCloseBookingHandoff.addEventListener('click', () => {
        closeBookingHandoffModal();
      });
    }

    const bookingHandoffBackdrop = document.getElementById('booking-handoff-backdrop');
    if (bookingHandoffBackdrop) {
      bookingHandoffBackdrop.addEventListener('click', () => {
        closeBookingHandoffModal();
      });
    }

    const inputBookingHandoffSuppress = document.getElementById('input-booking-handoff-suppress');
    if (inputBookingHandoffSuppress) {
      inputBookingHandoffSuppress.addEventListener('change', () => {
        setBookingHandoffSuppressed(Boolean(inputBookingHandoffSuppress.checked));
      });
    }

    const bookingHandoffCtaGroup = document.getElementById('booking-handoff-cta-group');
    if (bookingHandoffCtaGroup) {
      bookingHandoffCtaGroup.addEventListener('click', (ev) => {
        const ctaLink =
          ev.target && typeof ev.target.closest === 'function'
            ? ev.target.closest('a[data-handoff-cta]')
            : null;
        if (!ctaLink) return;
        const propH = state.bookingHandoffProposal;
        if (propH) {
          markOutboundBookingProposal(propH);
          if (window.FVP_M6 && typeof window.FVP_M6.onOutboundBookingClick === 'function') {
            const hrefStr = String(ctaLink.getAttribute('href') || '');
            const outboundTarget = hrefStr.includes('google.com/travel/flights')
              ? 'GOOGLE_FLIGHTS'
              : 'ELAL_BOOKING';
            const ctaVariant = ctaLink.getAttribute('data-handoff-cta') || 'full_party';
            window.FVP_M6.onOutboundBookingClick(propH, outboundTarget, ctaVariant);
          }
        }
        closeBookingHandoffModal({ restoreFocus: true });
      });
      bookingHandoffCtaGroup.addEventListener('auxclick', (ev) => {
        if (ev.button !== 1) return;
        const ctaLink =
          ev.target && typeof ev.target.closest === 'function'
            ? ev.target.closest('a[data-handoff-cta]')
            : null;
        if (!ctaLink) return;
        const propH = state.bookingHandoffProposal;
        if (propH) {
          markOutboundBookingProposal(propH);
          if (window.FVP_M6 && typeof window.FVP_M6.onOutboundBookingClick === 'function') {
            const hrefStr = String(ctaLink.getAttribute('href') || '');
            const outboundTarget = hrefStr.includes('google.com/travel/flights')
              ? 'GOOGLE_FLIGHTS'
              : 'ELAL_BOOKING';
            const ctaVariant = ctaLink.getAttribute('data-handoff-cta') || 'full_party';
            window.FVP_M6.onOutboundBookingClick(propH, outboundTarget, ctaVariant);
          }
        }
      });
    }

    const btnHeaderAuth = document.getElementById('btn-header-auth');
    if (btnHeaderAuth) {
      btnHeaderAuth.addEventListener('click', () => {
        if (!(state.auth && state.auth.authenticated)) {
          startGoogleSignIn();
          return;
        }
        setAuthPopoverOpen(!state.isAuthPopoverOpen, { opener: btnHeaderAuth });
      });
    }

    const btnHeaderAccount = document.getElementById('btn-header-account');
    if (btnHeaderAccount) {
      btnHeaderAccount.addEventListener('click', () => {
        setAuthPopoverOpen(!state.isAuthPopoverOpen, { opener: btnHeaderAccount });
      });
    }

    const btnGoogleSignin = document.getElementById('btn-google-signin');
    if (btnGoogleSignin) {
      btnGoogleSignin.addEventListener('click', () => {
        startGoogleSignIn();
      });
    }

    const btnHeaderSignout = document.getElementById('btn-header-signout');
    if (btnHeaderSignout) {
      btnHeaderSignout.addEventListener('click', () => {
        setAuthPopoverOpen(false, { restoreFocus: false });
        handleSignOut();
      });
    }

    const btnSignout = document.getElementById('btn-signout');
    if (btnSignout) {
      btnSignout.addEventListener('click', () => {
        handleSignOut();
      });
    }

    const btnDeleteProfile = document.getElementById('btn-delete-profile');
    if (btnDeleteProfile) {
      btnDeleteProfile.addEventListener('click', () => {
        state.confirmingDeleteProfile = !state.confirmingDeleteProfile;
        renderAuthControls();
      });
    }

    const btnCancelDelete = document.getElementById('btn-cancel-delete-profile');
    if (btnCancelDelete) {
      btnCancelDelete.addEventListener('click', () => {
        state.confirmingDeleteProfile = false;
        renderAuthControls();
      });
    }

    const btnConfirmDelete = document.getElementById('btn-confirm-delete-profile');
    if (btnConfirmDelete) {
      btnConfirmDelete.addEventListener('click', () => {
        handleDeleteSavedProfile();
      });
    }

    const inputNotifOptIn = document.getElementById('input-notifications-opt-in');
    if (inputNotifOptIn) {
      inputNotifOptIn.addEventListener('change', async () => {
        state.notificationsOptIn = Boolean(inputNotifOptIn.checked);
        if (state.auth && state.auth.authenticated) {
          try {
            const res = await apiSend('PUT', '/api/v1/auth/notifications', {
              notifications_enabled: state.notificationsOptIn,
              notification_preferences: {
                award_seat_alerts: state.notificationsOptIn,
                holiday_reminders: state.notificationsOptIn,
                preferred_locale: state.locale === 'en' ? 'en' : 'he'
              }
            });
            if (res && res.user) {
              state.auth.user = res.user;
              syncMarketingStateFromUser(res.user);
            }
            state.saveFeedbackHe = state.notificationsOptIn
              ? '✓ התראות המייל על מושבי בונוס הופעלו בחשבון.'
              : '✓ התראות המייל על מושבי בונוס כובו (המעקב בתוך האתר ממשיך לפעול).';
            state.saveFeedbackEn = state.notificationsOptIn
              ? '✓ Bonus seat email alerts enabled.'
              : '✓ Bonus seat email alerts disabled (in-app tracking stays active).';
            renderAuthControls();
            if (window.FVP_M6 && typeof window.FVP_M6.onNotificationsChanged === 'function') {
              window.FVP_M6.onNotificationsChanged(state.notificationsOptIn);
            } else if (window.FVP_M6 && typeof window.FVP_M6.onAuthLoaded === 'function') {
              window.FVP_M6.onAuthLoaded();
            }
          } catch (err) {
            if (err && err.status === 401) {
              await handleSignOut();
            }
          }
        }
      });
    }

    const inputMarketingOptIn = document.getElementById('input-marketing-opt-in');
    if (inputMarketingOptIn) {
      inputMarketingOptIn.addEventListener('change', async () => {
        const nextOptIn = Boolean(inputMarketingOptIn.checked);
        await saveMarketingPreferences(
          {
            marketing_opt_in: nextOptIn,
            marketing_topics: { ...(state.marketingTopics || {}) }
          },
          {
            feedbackHe: nextOptIn
              ? '✓ נרשמת לעדכוני מבצעי שלישי ויעדים חמים במייל.'
              : '✓ עדכוני המבצעים במייל כובו (התראות צייד הבונוסים לא הושפעו).',
            feedbackEn: nextOptIn
              ? '✓ Subscribed to Tuesday deals & hot drops emails.'
              : '✓ Marketing emails turned off (Bonus Hunter alerts unaffected).'
          }
        );
      });
    }

    const marketingTopicInputs = [
      ['input-marketing-topic-tuesday', 'tuesday_deals'],
      ['input-marketing-topic-hot', 'hot_drops'],
      ['input-marketing-topic-holidays', 'holidays_weekends']
    ];
    marketingTopicInputs.forEach(([elId, topicKey]) => {
      const topicEl = document.getElementById(elId);
      if (!topicEl) return;
      topicEl.addEventListener('change', async () => {
        const nextTopics = {
          ...(state.marketingTopics || {
            tuesday_deals: true,
            hot_drops: true,
            holidays_weekends: true
          }),
          [topicKey]: Boolean(topicEl.checked)
        };
        await saveMarketingPreferences(
          {
            marketing_topics: nextTopics
          },
          {
            feedbackHe: '✓ העדפות נושאי הדיוור עודכנו.',
            feedbackEn: '✓ Newsletter topic preferences updated.'
          }
        );
      });
    });

    const btnMarketingBannerAccept = document.getElementById('btn-marketing-banner-accept');
    if (btnMarketingBannerAccept) {
      btnMarketingBannerAccept.addEventListener('click', async () => {
        await saveMarketingPreferences(
          {
            marketing_opt_in: true,
            marketing_banner_dismissed: true
          },
          {
            feedbackHe: '✓ הצטרפת לעדכוני מבצעי שלישי ויעדים חמים במייל.',
            feedbackEn: '✓ You are subscribed to Tuesday deals & hot drops emails.'
          }
        );
      });
    }

    const btnMarketingBannerDecline = document.getElementById('btn-marketing-banner-decline');
    if (btnMarketingBannerDecline) {
      btnMarketingBannerDecline.addEventListener('click', async () => {
        await saveMarketingPreferences({
          marketing_opt_in: false,
          marketing_banner_dismissed: true
        });
      });
    }

    const btnMarketingBannerClose = document.getElementById('btn-marketing-banner-close');
    if (btnMarketingBannerClose) {
      btnMarketingBannerClose.addEventListener('click', async () => {
        await saveMarketingPreferences({
          marketing_banner_dismissed: true
        });
      });
    }

    const btnAddChild = document.getElementById('btn-add-child');
    if (btnAddChild) {
      btnAddChild.addEventListener('click', (ev) => {
        ev.preventDefault();
        ev.stopPropagation();
        if (!state.profile) state.profile = createCleanGuestProfile();
        const detailsEl = btnAddChild.closest('details');
        if (detailsEl) detailsEl.open = true;
        const defaultAge = 7;
        state.profile.children.push({
          id: generateClientChildId(),
          child_name: 'ילד/ה',
          birth_date: null,
          child_age_years: defaultAge,
          passenger_Current_type: 'CHILD',
          framework_type: suggestFrameworkByAge(defaultAge),
          school_week_days: 5,
          holiday_extension_mode: 'NITZANIM_FULL_WITH_JULY',
          treat_camp_as_vacation: true,
          bagrut_blackout_dates: []
        });
        state.profileDirty = true;
        syncPlanningModeUi();
        renderProfileControls();
        refreshClientHolidaysOnProfileEdit();
        renderCalendarTable();
        renderWorkplaceCalendarTable();
      });
    }

    document.body.addEventListener('input', (ev) => {
      const target = ev.target;
      if (!target || !state.profile) return;
      if (target.hasAttribute('data-child-age')) {
        const idx = Number(target.getAttribute('data-child-age'));
        if (state.profile.children[idx] && target.value !== '') {
          const newAge = Number(target.value);
          state.profile.children[idx].child_age_years = newAge;
          state.profile.children[idx].passenger_Current_type =
            newAge < 2 ? 'INFANT_LAP' : newAge <= 11 ? 'CHILD' : 'YOUTH';
          state.profileDirty = true;
          syncSearchDirtyState();
        }
      }
    });

    document.body.addEventListener('change', (ev) => {
      const target = ev.target;
      if (!target || !state.profile) return;
      if (target.hasAttribute('data-child-age')) {
        const idx = Number(target.getAttribute('data-child-age'));
        const newAge = Number(target.value || 0);
        state.profile.children[idx].child_age_years = newAge;
        state.profile.children[idx].passenger_Current_type =
          newAge < 2 ? 'INFANT_LAP' : newAge <= 11 ? 'CHILD' : 'YOUTH';
        if (
          state.profile.children[idx].framework_type !== null ||
          state.dateSelectionMode !== 'SPECIFIC_DATES'
        ) {
          state.profile.children[idx].framework_type = suggestFrameworkByAge(newAge);
        }
        state.profileDirty = true;
        renderProfileControls();
        refreshClientHolidaysOnProfileEdit();
        syncSearchDirtyState();
      } else if (target.hasAttribute('data-child-fw')) {
        const idx = Number(target.getAttribute('data-child-fw'));
        const val = target.value;
        state.profile.children[idx].framework_type = val === '' ? null : val;
        state.profileDirty = true;
        refreshClientHolidaysOnProfileEdit();
        syncSearchDirtyState();
      }
    });

    document.body.addEventListener('click', (ev) => {
      const target = ev.target;
      if (!target) return;
      const detailsToggleBtn =
        typeof target.closest === 'function'
          ? target.closest('.bf-details-toggle')
          : null;
      if (detailsToggleBtn) {
        const drawerId = detailsToggleBtn.getAttribute('aria-controls');
        const drawerEl = drawerId
          ? document.getElementById(drawerId)
          : (detailsToggleBtn.parentElement && detailsToggleBtn.parentElement.querySelector('.bf-details-drawer'));
        if (drawerEl) {
          const willOpen = drawerEl.hidden;
          drawerEl.hidden = !willOpen;
          detailsToggleBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
          detailsToggleBtn.classList.toggle('is-open', willOpen);
          const lblEl = detailsToggleBtn.querySelector('.bf-details-toggle-label');
          if (lblEl) {
            const nextLabel = detailsToggleBtn.getAttribute(willOpen ? 'data-label-open' : 'data-label-closed');
            if (nextLabel) lblEl.textContent = nextLabel;
          }
          const hintEl = detailsToggleBtn.querySelector('.bf-details-toggle-hint');
          if (hintEl) {
            hintEl.hidden = willOpen;
          }
        }
        closeAllCardMoreMenus(null);
        return;
      }
      const cardMoreBtn =
        typeof target.closest === 'function'
          ? target.closest('.btn-card-more')
          : null;
      if (cardMoreBtn) {
        const wrapEl = cardMoreBtn.closest('.card-more-wrap');
        const menuEl = wrapEl ? wrapEl.querySelector('.card-more-menu') : null;
        if (wrapEl && menuEl) {
          const willOpen = menuEl.hidden;
          closeAllCardMoreMenus(willOpen ? wrapEl : null);
          closeAllKpiTooltips(null);
          menuEl.hidden = !willOpen;
          cardMoreBtn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
          wrapEl.classList.toggle('is-open', willOpen);
          const parentCard = wrapEl.closest('.proposal-card');
          if (parentCard) {
            parentCard.classList.toggle('has-open-menu', willOpen);
          }
        }
        return;
      }
      const shareTriggerBtn =
        typeof target.closest === 'function'
          ? target.closest('[data-share-plan-trigger="true"]')
          : null;
      if (shareTriggerBtn) {
        const moreWrap = shareTriggerBtn.closest('.card-more-wrap');
        const moreTrigger =
          (moreWrap && moreWrap.querySelector('.btn-card-more')) || shareTriggerBtn;
        closeAllCardMoreMenus(null);
        const proposal = resolveProposalFromTrigger(shareTriggerBtn);
        if (proposal) {
          if (window.FVP_M6 && typeof window.FVP_M6.onOpenProposal === 'function') {
            window.FVP_M6.onOpenProposal(proposal, 'share_modal');
          }
          openSharePlanModal(proposal, { opener: moreTrigger });
        }
        return;
      }
      const guideTriggerBtn =
        typeof target.closest === 'function'
          ? target.closest('[data-booking-guide-trigger="true"]')
          : null;
      if (guideTriggerBtn) {
        const moreWrap = guideTriggerBtn.closest('.card-more-wrap');
        const moreTrigger =
          (moreWrap && moreWrap.querySelector('.btn-card-more')) || guideTriggerBtn;
        closeAllCardMoreMenus(null);
        const proposal = resolveProposalFromTrigger(guideTriggerBtn);
        if (proposal) {
          if (window.FVP_M6 && typeof window.FVP_M6.onOpenProposal === 'function') {
            window.FVP_M6.onOpenProposal(proposal, 'booking_guide');
          }
          openBookingHandoffModal(proposal, { opener: moreTrigger });
        }
        return;
      }
      if (typeof target.closest !== 'function' || !target.closest('.card-more-wrap')) {
        closeAllCardMoreMenus(null);
      }
      const elalBookLink =
        typeof target.closest === 'function'
          ? target.closest('a.btn-elal-book[data-elal-book-link="true"]')
          : null;
      if (elalBookLink) {
        const propB = resolveProposalFromTrigger(elalBookLink);
        const isUnmodifiedLeft =
          ev.button === 0 &&
          !ev.metaKey &&
          !ev.ctrlKey &&
          !ev.shiftKey &&
          !ev.altKey &&
          !ev.defaultPrevented;
        if (isUnmodifiedLeft && !isBookingHandoffSuppressed()) {
          const proposal = propB;
          if (proposal) {
            if (window.FVP_M6 && typeof window.FVP_M6.onOpenProposal === 'function') {
              window.FVP_M6.onOpenProposal(proposal, 'booking_modal');
            }
            ev.preventDefault();
            const bookDir = elalBookLink.getAttribute('data-elal-book-direction') || null;
            openBookingHandoffModal(proposal, { opener: elalBookLink, direction: bookDir });
            return;
          }
        }
        if (propB) {
          markOutboundBookingProposal(propB, elalBookLink.closest('.proposal-card'));
          if (window.FVP_M6) {
            if (typeof window.FVP_M6.onOpenProposal === 'function') {
              window.FVP_M6.onOpenProposal(propB, 'direct_book');
            }
            if (typeof window.FVP_M6.onOutboundBookingClick === 'function') {
              const hrefStr = String(elalBookLink.getAttribute('href') || '');
              const outboundTarget = hrefStr.includes('google.com/travel/flights')
                ? 'GOOGLE_FLIGHTS'
                : 'ELAL_BOOKING';
              window.FVP_M6.onOutboundBookingClick(
                propB,
                outboundTarget,
                elalBookLink.getAttribute('data-elal-book-direction') || 'full_party'
              );
            }
          }
        }
        return;
      }
      const destQuickBtn = target.closest('[data-dest-quick]');
      if (destQuickBtn) {
        const qCode = String(destQuickBtn.getAttribute('data-dest-quick') || '').trim().toUpperCase();
        if (qCode === 'ANYWHERE') {
          toggleDestinationSelection('ANYWHERE');
          setDestPickerOpen(false);
        } else if (qCode) {
          toggleDestinationSelection(qCode);
        }
        return;
      }
      const holidayDirectBtn = target.closest('.btn-holiday-direct-search');
      if (holidayDirectBtn) {
        const rawCode = String(holidayDirectBtn.getAttribute('data-search-holiday-code') || '').trim().toUpperCase();
        const startIso = String(holidayDirectBtn.getAttribute('data-search-start') || '').trim().slice(0, 10);
        const endIso = String(holidayDirectBtn.getAttribute('data-search-end') || '').trim().slice(0, 10);
        const normCode = rawCode === 'YOM_KIPPUR_SUKKOT' ? 'YOM_KIPPUR_SUKKOT_BRIDGE' : rawCode;
        const selectEl = document.getElementById('select-direct-holiday');
        const optVals = selectEl ? Array.from(selectEl.options || []).map((o) => String(o.value || '').toUpperCase()) : [];
        let matchedCode = '';
        if (optVals.includes(rawCode)) matchedCode = rawCode;
        else if (optVals.includes(normCode)) matchedCode = normCode;
        else if (rawCode.includes('SUKKOT') && optVals.includes('SUKKOT')) matchedCode = 'SUKKOT';

        const refTodayDirect = getAsOfOverrideIso() || getReferenceToday();
        if (matchedCode && selectEl && startIso && startIso >= refTodayDirect) {
          const matchedOpt = Array.from(selectEl.options || []).find(
            (o) => String(o.value || '').toUpperCase() === matchedCode
          );
          const optYear = Number((matchedOpt && matchedOpt.dataset && matchedOpt.dataset.year) || 0);
          const rowYear = Number(startIso.slice(0, 4) || 0);
          if (optYear > 0 && rowYear > 0 && rowYear !== optYear) {
            matchedCode = '';
          }
        }

        if (matchedCode && selectEl) {
          setDateMode('HOLIDAY_DIRECT_INTENT');
          state.smartPreset =
            matchedCode === 'BEST_YEAR_MAXIMIZER'
              ? 'BEST_YEAR_MAXIMIZER'
              : (matchedCode === 'WEEKEND_GETAWAY' ? 'WEEKEND_GETAWAY' : 'HOLIDAY_PICKER');
          selectEl.value = matchedCode;
          state.userSelectedHoliday = true;
          state.userEditedMinNights = false;
          state.userEditedMaxNights = false;
          const opt = selectEl.selectedOptions && selectEl.selectedOptions[0];
          const days = Number((opt && opt.dataset && opt.dataset.days) || 7);
          const recDays = opt && opt.dataset && opt.dataset.recDays ? Number(opt.dataset.recDays) : days;
          const recMin = opt && opt.dataset && opt.dataset.recMinNights ? Number(opt.dataset.recMinNights) : undefined;
          const recMax = opt && opt.dataset && opt.dataset.recMaxNights ? Number(opt.dataset.recMaxNights) : undefined;
          const calMode =
            (opt && opt.dataset && opt.dataset.calendarMode) ||
            (isWorkplaceModeProfile(state.profile) ? 'WORKPLACE' : 'MOE');
          applyHolidayDurationDefault(
            {
              holidayCode: matchedCode,
              holidayDays: days,
              recommendedTripDays: recDays,
              recommendedMinNights: recMin,
              recommendedMaxNights: recMax,
              calendarMode: calMode
            },
            { forceBoth: true }
          );
          syncSmartSearchUi();
        } else if (startIso) {
          const refToday = getAsOfOverrideIso() || getReferenceToday();
          const resolvedWindow = (() => {
            if (startIso >= refToday) {
              return {
                start: startIso,
                end: endIso && endIso > startIso ? endIso : addDaysIso(startIso, 4)
              };
            }
            const curSy = inferSchoolYearForIso(refToday);
            const baseY1 = Number(curSy.split('-')[0]) || Number(refToday.slice(0, 4));
            if (rawCode) {
              for (let i = 0; i < 3; i += 1) {
                const sy = `${baseY1 + i}-${baseY1 + i + 1}`;
                const wpRows = projectWorkplaceHolidaysClient(sy);
                const wpHit = wpRows.find(
                  (r) => String(r.holiday_code || '').toUpperCase() === rawCode && r.start_date >= refToday
                );
                if (wpHit) {
                  const s = String(wpHit.start_date).slice(0, 10);
                  const e = String(wpHit.end_date || '').slice(0, 10);
                  return { start: s, end: e && e > s ? e : addDaysIso(s, 4) };
                }
                const moeRows = projectSchoolYearPeriods(sy);
                const moeHit = moeRows.find(
                  (r) => String(r.code || '').toUpperCase() === rawCode && r.start >= refToday
                );
                if (moeHit) {
                  const s = String(moeHit.start).slice(0, 10);
                  const e = String(moeHit.end || '').slice(0, 10);
                  return { start: s, end: e && e > s ? e : addDaysIso(s, 4) };
                }
              }
            }
            const origSpan = endIso && endIso > startIso ? diffDaysIso(startIso, endIso) : 4;
            const p = parseIsoParts(startIso);
            if (p) {
              let yr = p.y;
              let cand = startIso;
              let guard = 0;
              while (cand < refToday && guard < 5) {
                yr += 1;
                const maxDay = new Date(Date.UTC(yr, p.m, 0)).getUTCDate();
                const d = Math.min(p.d, maxDay);
                cand = `${yr}-${String(p.m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
                guard += 1;
              }
              return { start: cand, end: addDaysIso(cand, Math.max(1, origSpan)) };
            }
            return { start: refToday, end: addDaysIso(refToday, 4) };
          })();
          setDateMode('SPECIFIC_DATES');
          const depEl = document.getElementById('input-dep-date');
          const retEl = document.getElementById('input-ret-date');
          if (depEl) depEl.value = resolvedWindow.start;
          if (retEl) retEl.value = resolvedWindow.end;
          state.userEditedManualDates = true;
          syncDateRangeTriggers();
          syncSearchFiltersSummary();
        }
        setCalendarVisibility(false, { restoreFocus: false });
        if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
          window.FVP_M6.closeDedicatedWorkspace();
        }
        if (typeof window !== 'undefined' && window.innerWidth < 1024) {
          setMobileActiveTab('results');
        }
        applyCabinFilterForProgrammaticSearch(null);
        runVacationSearch().then((ok) => {
          if (ok && window.FVP_M6 && typeof window.FVP_M6.showToast === 'function') {
            const isHe = state.locale === 'he';
            window.FVP_M6.showToast(
              isHe ? '✈️ מציג טיסות לחג שנבחר' : '✈️ Showing flights for selected holiday',
              false
            );
          }
        });
        return;
      }
      const destOptBtn = target.closest('[data-dest-option]');
      if (destOptBtn) {
        const optCode = destOptBtn.getAttribute('data-dest-option');
        toggleDestinationSelection(optCode);
        if (optCode === 'ANYWHERE') {
          setDestPickerOpen(false);
        }
        return;
      }
      const removeDestBtn = target.closest('[data-remove-dest]');
      if (removeDestBtn) {
        toggleDestinationSelection(removeDestBtn.getAttribute('data-remove-dest'));
        return;
      }
      const clearAllDestBtn = target.closest('#btn-dest-clear-all');
      if (clearAllDestBtn) {
        toggleDestinationSelection('ANYWHERE');
        return;
      }
      if (state.isDestPickerOpen && !target.closest('#destination-multiselect')) {
        setDestPickerOpen(false);
      }
      if (
        state.isDateRangePickerOpen &&
        !target.closest('#date-range-popover') &&
        !target.closest('#controls-specific-dates')
      ) {
        closeDateRangePicker({ restoreFocus: false });
      }
      if (state.desktopMenuMode !== 'closed' && !target.closest('#desktop-menu-wrap')) {
        setDesktopMenuMode('closed');
      }
      if (state.isAuthPopoverOpen && !target.closest('#header-auth-wrap')) {
        setAuthPopoverOpen(false, { restoreFocus: false });
      }
      const cancelActiveSearchBtn = target.closest('#btn-cancel-active-search');
      if (cancelActiveSearchBtn) {
        cancelActiveSearch();
        return;
      }
      const focusMatmidBtn = target.closest('[data-focus-matmid]');
      if (focusMatmidBtn) {
        setProfileSheetOpen(true, { focusMatmid: true, opener: focusMatmidBtn });
        return;
      }
      const presearchRunBtn = target.closest('#btn-presearch-run-now');
      if (presearchRunBtn) {
        if (typeof window !== 'undefined' && window.innerWidth < 1024) {
          setMobileActiveTab('results');
        }
        runVacationSearch();
        return;
      }
      const presearchPresetBtn = target.closest('[data-presearch-preset]');
      if (presearchPresetBtn) {
        const presetKind = String(presearchPresetBtn.getAttribute('data-presearch-preset') || '');
        if (presetKind === 'flexible_range') {
          setDateMode('SPECIFIC_DATES');
          setDateWindowMode('FLEXIBLE_RANGE');
          if (typeof window !== 'undefined' && window.innerWidth < 1024) {
            setMobileActiveTab('search');
          }
          const flexTrigger = document.getElementById('btn-flex-window-trigger');
          if (flexTrigger && typeof flexTrigger.focus === 'function') {
            flexTrigger.focus();
          }
          openDateRangePicker('flex');
          return;
        }
        if (presetKind === 'specific_dates') {
          setDateMode('SPECIFIC_DATES');
          setDateWindowMode('EXACT');
          if (typeof window !== 'undefined' && window.innerWidth < 1024) {
            setMobileActiveTab('search');
          }
          const depTrigger = document.getElementById('btn-dep-date-trigger');
          if (depTrigger && typeof depTrigger.focus === 'function') {
            depTrigger.focus();
          }
          openDateRangePicker('dep');
          return;
        }
        if (presetKind === 'weekend_getaway') {
          setDateMode('HOLIDAY_DIRECT_INTENT');
          setSmartPreset('WEEKEND_GETAWAY');
          state.selectedDestinations = [];
          syncNativeSelectFromDestState();
          renderDestinationMultiSelect();
          if (typeof window !== 'undefined' && window.innerWidth < 1024) {
            setMobileActiveTab('results');
          }
          applyCabinFilterForProgrammaticSearch(null);
          runVacationSearch();
          return;
        }
        const presetHoliday = String(presearchPresetBtn.getAttribute('data-preset-holiday') || '').trim();
        const presetYear = String(presearchPresetBtn.getAttribute('data-preset-year') || '').trim();
        setDateMode('HOLIDAY_DIRECT_INTENT');
        state.selectedDestinations = [];
        syncNativeSelectFromDestState();
        renderDestinationMultiSelect();
        if (presetHoliday === 'BEST_YEAR_MAXIMIZER') {
          setSmartPreset('BEST_YEAR_MAXIMIZER');
        } else {
          setSmartPreset('HOLIDAY_PICKER', { holidayCode: presetHoliday });
          const holSel = document.getElementById('select-direct-holiday');
          if (holSel && presetHoliday) {
            const matchIdx = Array.from(holSel.options || []).findIndex(
              (o) =>
                String(o.value) === presetHoliday &&
                (!presetYear || !o.dataset || !o.dataset.year || String(o.dataset.year) === presetYear)
            );
            if (matchIdx >= 0) {
              holSel.selectedIndex = matchIdx;
              state.userSelectedHoliday = true;
            }
          }
        }
        if (typeof window !== 'undefined' && window.innerWidth < 1024) {
          setMobileActiveTab('results');
        }
        applyCabinFilterForProgrammaticSearch(null);
        runVacationSearch();
        return;
      }
      const awardHelpActionBtn = target.closest('[data-award-help-action]');
      if (awardHelpActionBtn) {
        const helpAction = String(awardHelpActionBtn.getAttribute('data-award-help-action') || '');
        if (helpAction === 'open-heatmap') {
          if (window.FVP_M6 && typeof window.FVP_M6.openDemandHeatmapView === 'function') {
            window.FVP_M6.openDemandHeatmapView({ onlyAvailable: true });
          }
          return;
        }
        if (helpAction === 'create-alert') {
          const pKey = String(awardHelpActionBtn.getAttribute('data-proposal-key') || '').trim();
          const pId = String(awardHelpActionBtn.getAttribute('data-award-help-proposal-id') || '').trim();
          let propObj = pKey ? getProposalByKey(pKey) : null;
          if (!propObj && pId) {
            const pool = (state.visibleRenderableProposals || []).concat(state.proposals || []);
            propObj = pool.find((item) => item && resolveProposalIdentity(item, '') === pId) || null;
          }
          const it = (propObj && propObj.itinerary) || {};
          const rawDest = String(it.destination_iata || '').trim().toUpperCase();
          const uiDest = rawDest ? normalizeDestCodeForUiSelect(rawDest) : '';
          const depIso = it.departure_date ? String(it.departure_date).slice(0, 10) : '';
          const retIso = it.return_date ? String(it.return_date).slice(0, 10) : '';
          const owInfo = propObj ? resolveOneWayState(propObj, it, resolveBonusDirectionInfo(it)) : null;
          const paxSummary = buildHouseholdPassengerSummary(state.lastSearchProfile || state.profile, it, state.locale === 'he');
          const tripN = Number(it.trip_nights || 0) || (depIso && retIso && retIso > depIso ? diffDaysIso(depIso, retIso) : 4);
          const prefill = {
            destination_iatas: uiDest && uiDest !== 'ANYWHERE' ? [uiDest] : getSelectedDestinationCodes().filter((c) => c !== 'ANYWHERE'),
            date_selection_mode: 'SPECIFIC_DATES',
            window_start_date: depIso || retIso || state.flexWindowStart || getReferenceToday(),
            window_end_date: retIso || depIso || state.flexWindowEnd || addDaysIso(getReferenceToday(), 30),
            min_trip_nights: Math.max(1, tripN - 1),
            max_trip_nights: Math.min(45, Math.max(1, tripN + 1)),
            holiday_code: null,
            required_seats: Math.max(1, Number(paxSummary && paxSummary.seatedCount ? paxSummary.seatedCount : 2)),
            preferred_cabins: normalizeSelectedCabins(state.selectedCabins),
            match_direction: owInfo && owInfo.isOneWay ? owInfo.oneWayDir : 'BOTH_DIRECTIONS'
          };
          if (window.FVP_M6 && typeof window.FVP_M6.openAlertPrefill === 'function') {
            window.FVP_M6.openAlertPrefill(prefill);
          } else if (window.FVP_M6 && typeof window.FVP_M6.openHunterView === 'function') {
            window.FVP_M6.openHunterView({ prefill });
          }
          return;
        }
      }
      const calmAltBtn = target.closest('.empty-calm-alt-btn[data-calm-dest][data-calm-month]');
      if (calmAltBtn) {
        const calmDest = String(calmAltBtn.getAttribute('data-calm-dest') || '').trim();
        const calmMonth = String(calmAltBtn.getAttribute('data-calm-month') || '').trim();
        if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.runFlexibleMonthSearch === 'function') {
          window.FVP_BRIDGE.runFlexibleMonthSearch(calmDest, calmMonth);
        }
        return;
      }
      const guestPersonalizeSigninBtn = target.closest('#btn-guest-personalize-signin');
      if (guestPersonalizeSigninBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        startGoogleSignIn({ activateFlycard: false, source: 'guest_personalize_banner' });
        return;
      }
      const dismissGuestPersonalizeBtn = target.closest('#btn-dismiss-guest-personalize');
      if (dismissGuestPersonalizeBtn) {
        ev.preventDefault();
        state.guestPersonalizeBannerDismissed = true;
        try {
          sessionStorage.setItem('fvp_guest_personalize_dismissed', '1');
        } catch (_err) {}
        renderGuestPersonalizeBanner();
        return;
      }
      const guestFlycardCtaBtn = target.closest('[data-guest-flycard-cta="true"]');
      if (guestFlycardCtaBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        startGoogleSignIn({ activateFlycard: true, source: 'card_flycard_cta' });
        return;
      }
      const openProfileFlycardBtn = target.closest('[data-open-profile-flycard="true"]');
      if (openProfileFlycardBtn) {
        ev.preventDefault();
        ev.stopPropagation();
        setProfileSheetOpen(true, { focusFlycard: true, opener: openProfileFlycardBtn });
        return;
      }
      const undoFlycardBtn = target.closest('#btn-undo-flycard-activation');
      if (undoFlycardBtn) {
        ev.preventDefault();
        const undoInfo = state.flycardUndoState || { prevHasFlycard: false, prevFlycardTier: 'NONE' };
        if (state.auth && state.auth.authenticated && state.profile) {
          const prevFc = Boolean(undoInfo.prevHasFlycard);
          const prevTier = prevFc
            ? (String(undoInfo.prevFlycardTier || '').trim().toUpperCase() || 'FLY_CARD')
            : 'NONE';
          state.profile.has_flycard = prevFc;
          state.profile.flycard_tier = prevTier;
          state.ignorePointsBudget = false;
          state.flycardUndoState = null;
          renderFlycardUndoBanner();
          renderProfileControls();
          apiSend('PUT', '/api/v1/profile', {
            ...state.profile,
            has_flycard: prevFc,
            flycard_tier: prevTier,
            notifications_enabled: Boolean(state.notificationsOptIn)
          })
            .then((saved) => {
              if (saved) {
                saved.passenger_loyalty_wallets = [];
                state.profile = saved;
                state.profileDirty = false;
              }
            })
            .catch(() => {})
            .finally(() => {
              renderProfileControls();
              runVacationSearch();
            });
        } else {
          state.flycardUndoState = null;
          renderFlycardUndoBanner();
        }
        return;
      }
      const dismissFlycardUndoBtn = target.closest('#btn-dismiss-flycard-undo');
      if (dismissFlycardUndoBtn) {
        state.flycardUndoState = null;
        renderFlycardUndoBanner();
        return;
      }
      const showOverBudgetBtn = target.closest('#btn-show-over-budget');
      if (showOverBudgetBtn) {
        state.ignorePointsBudget = true;
        runVacationSearch(canPreserveTuesdayRoundTripSearch() ? { preserveTuesdayNotice: true } : undefined);
        return;
      }
      const restorePointsBudgetBtn = target.closest('#btn-restore-points-budget');
      if (restorePointsBudgetBtn) {
        state.ignorePointsBudget = false;
        runVacationSearch(canPreserveTuesdayRoundTripSearch() ? { preserveTuesdayNotice: true } : undefined);
        return;
      }
      const enableFlycardFromEmptyBtn = target.closest('#btn-enable-flycard-from-empty');
      if (enableFlycardFromEmptyBtn) {
        if (state.auth && state.auth.authenticated && state.profile) {
          state.profile.has_flycard = true;
          state.profile.flycard_tier = 'FLY_CARD';
          state.ignorePointsBudget = false;
          renderProfileControls();
          apiSend('PUT', '/api/v1/profile', {
            ...state.profile,
            has_flycard: true,
            flycard_tier: 'FLY_CARD',
            notifications_enabled: Boolean(state.notificationsOptIn)
          })
            .then((saved) => {
              if (saved) {
                saved.passenger_loyalty_wallets = [];
                state.profile = saved;
                state.profileDirty = false;
              }
            })
            .catch(() => {})
            .finally(() => {
              renderProfileControls();
              runVacationSearch(canPreserveTuesdayRoundTripSearch() ? { preserveTuesdayNotice: true } : undefined);
            });
        }
        return;
      }
      const clearBudgetEmptyBtn = target.closest('#btn-empty-clear-budget');
      if (clearBudgetEmptyBtn) {
        setWorkdaysBudgetValue(
          null,
          true,
          canPreserveTuesdayRoundTripSearch() ? { preserveTuesdayNotice: true } : undefined
        );
        return;
      }
      const tuesdayFallbackOneWayBtn = target.closest('[data-tuesday-fallback-oneway="true"]');
      if (tuesdayFallbackOneWayBtn) {
        clearTuesdayPrefillNotice();
        runVacationSearch();
        return;
      }
      const clearCabinBtn = target.closest('#btn-clear-cabin-filter, #btn-empty-show-all-cabins');
      if (clearCabinBtn) {
        applyCabinFilterForProgrammaticSearch(null);
        runVacationSearch();
        return;
      }
      const groupActionBtn = target.closest('[data-group-action]');
      if (groupActionBtn) {
        const action = String(groupActionBtn.getAttribute('data-group-action') || '');
        if (action === 'show-all-cabins') {
          applyCabinFilterForProgrammaticSearch(null);
          runVacationSearch();
          return;
        }
        if (action === 'widen-flex-4') {
          if (getUiDateMode() !== 'SPECIFIC_DATES') {
            setDateMode('SPECIFIC_DATES');
          }
          setDateWindowMode('EXACT');
          const flexEl = document.getElementById('input-flex-days');
          if (flexEl) flexEl.value = '4';
          syncDateFlexPresetsUi();
          syncSearchFiltersSummary();
          runVacationSearch();
          return;
        }
      }
      const toggleFeedBtn = target.closest('[data-toggle-all-proposals]');
      if (toggleFeedBtn) {
        state.showAllProposals = !state.showAllProposals;
        renderProposals();
        return;
      }
      const kpiCellEl =
        typeof target.closest === 'function'
          ? target.closest(KPI_TOOLTIP_HOST_SELECTOR)
          : null;
      if (kpiCellEl) {
        const triggerEl =
          typeof target.closest === 'function'
            ? target.closest('[data-tooltip-trigger="true"]')
            : null;
        if (isTouchOnlyTooltipClick(ev)) {
          if (!triggerEl) {
            closeAllKpiTooltips(null);
            if (
              document.activeElement &&
              typeof document.activeElement.closest === 'function' &&
              document.activeElement.closest(KPI_TOOLTIP_HOST_SELECTOR)
            ) {
              document.activeElement.blur();
            }
            if (
              hasFineHoverPointer() &&
              typeof kpiCellEl.matches === 'function' &&
              kpiCellEl.matches(':hover, :focus-within')
            ) {
              kpiCellEl.classList.add('is-tooltip-dismissed');
            }
            return;
          }
          const wasDismissed = kpiCellEl.classList.contains('is-tooltip-dismissed');
          const willOpen = wasDismissed || !kpiCellEl.classList.contains('is-tooltip-open');
          closeAllKpiTooltips(willOpen ? kpiCellEl : null);
          const shouldDismissSelf =
            !willOpen &&
            hasFineHoverPointer() &&
            typeof kpiCellEl.matches === 'function' &&
            kpiCellEl.matches(':hover, :focus-within');
          kpiCellEl.classList.toggle('is-tooltip-dismissed', shouldDismissSelf);
          kpiCellEl.classList.toggle('is-tooltip-open', willOpen);
          syncKpiTooltipAriaExpanded(kpiCellEl, willOpen);
          if (
            !willOpen &&
            document.activeElement &&
            kpiCellEl.contains(document.activeElement)
          ) {
            document.activeElement.blur();
          }
          const parentScoreHdr = kpiCellEl.closest('.stub-score-header');
          if (parentScoreHdr) {
            parentScoreHdr.classList.toggle('has-open-inline-kpi', willOpen);
          }
          const parentCard = kpiCellEl.closest('.proposal-card');
          if (parentCard) {
            parentCard.classList.toggle('has-open-tooltip', willOpen);
          }
          kpiTooltipOpenedScrollY = willOpen ? window.scrollY : null;
          if (willOpen) {
            syncKpiTooltipDirection(kpiCellEl);
          }
          return;
        }
        const wasDismissed = kpiCellEl.classList.contains('is-tooltip-dismissed');
        const willOpen = wasDismissed || !kpiCellEl.classList.contains('is-tooltip-open');
        closeAllKpiTooltips(willOpen ? kpiCellEl : null);
        const shouldDismissSelf =
          !willOpen &&
          (typeof kpiCellEl.matches !== 'function' || kpiCellEl.matches(':hover, :focus-within'));
        kpiCellEl.classList.toggle('is-tooltip-dismissed', shouldDismissSelf);
        kpiCellEl.classList.toggle('is-tooltip-open', willOpen);
        syncKpiTooltipAriaExpanded(kpiCellEl, willOpen);
        const parentScoreHdr = kpiCellEl.closest('.stub-score-header');
        if (parentScoreHdr) {
          parentScoreHdr.classList.toggle('has-open-inline-kpi', willOpen);
        }
        const parentCard = kpiCellEl.closest('.proposal-card');
        if (parentCard) {
          parentCard.classList.toggle('has-open-tooltip', willOpen);
        }
        kpiTooltipOpenedScrollY = willOpen ? window.scrollY : null;
        if (willOpen) {
          syncKpiTooltipDirection(kpiCellEl);
        }
        return;
      }
      closeAllKpiTooltips(null);
      if (
        document.activeElement &&
        typeof document.activeElement.closest === 'function' &&
        document.activeElement.closest(KPI_TOOLTIP_HOST_SELECTOR)
      ) {
        document.activeElement.blur();
      }
      if (!state.profile) return;
      const removeChildBtn = target.closest('[data-remove-child]');
      if (removeChildBtn) {
        const idx = Number(removeChildBtn.getAttribute('data-remove-child'));
        state.profile.children.splice(idx, 1);
        state.profileDirty = true;
        syncPlanningModeUi();
        renderProfileControls();
        refreshClientHolidaysOnProfileEdit();
        renderCalendarTable();
        renderWorkplaceCalendarTable();
      }
    });

    document.body.addEventListener('auxclick', (ev) => {
      if (ev.button !== 1) return;
      const target = ev.target;
      if (!target || typeof target.closest !== 'function') return;
      const elalBookLink = target.closest('a.btn-elal-book[data-elal-book-link="true"]');
      if (!elalBookLink) return;
      const propB = resolveProposalFromTrigger(elalBookLink);
      if (!propB) return;
      markOutboundBookingProposal(propB, elalBookLink.closest('.proposal-card'));
      if (window.FVP_M6) {
        if (typeof window.FVP_M6.onOpenProposal === 'function') {
          window.FVP_M6.onOpenProposal(propB, 'direct_book');
        }
        if (typeof window.FVP_M6.onOutboundBookingClick === 'function') {
          const hrefStr = String(elalBookLink.getAttribute('href') || '');
          const outboundTarget = hrefStr.includes('google.com/travel/flights')
            ? 'GOOGLE_FLIGHTS'
            : 'ELAL_BOOKING';
          window.FVP_M6.onOutboundBookingClick(
            propB,
            outboundTarget,
            elalBookLink.getAttribute('data-elal-book-direction') || 'full_party'
          );
        }
      }
    });

    document.addEventListener(
      'pointerdown',
      (ev) => {
        if (ev && typeof ev.pointerType === 'string') {
          lastKpiPointerType = ev.pointerType;
        }
      },
      { capture: true, passive: true }
    );

    window.addEventListener(
      'scroll',
      () => {
        if (kpiTooltipOpenedScrollY === null) return;
        if (Math.abs(window.scrollY - kpiTooltipOpenedScrollY) > 16) {
          closeAllKpiTooltips(null);
          if (
            document.activeElement &&
            typeof document.activeElement.closest === 'function' &&
            document.activeElement.closest(KPI_TOOLTIP_HOST_SELECTOR)
          ) {
            document.activeElement.blur();
          }
          if (hasFineHoverPointer()) {
            document
              .querySelectorAll(
                '.stub-ctos-badge:hover, .stub-ctos-badge:focus-within, .kpi-cell:hover, .kpi-cell:focus-within, .stub-weather-card:hover, .stub-weather-card:focus-within'
              )
              .forEach((el) => {
                el.classList.add('is-tooltip-dismissed');
                el.classList.remove('is-tooltip-open');
                syncKpiTooltipAriaExpanded(el, false);
              });
          }
        }
      },
      { passive: true }
    );

    document.body.addEventListener('pointerover', (ev) => {
      if (!hasFineHoverPointer()) return;
      if (ev.pointerType && ev.pointerType !== 'mouse') return;
      const target = ev.target;
      if (!target || typeof target.closest !== 'function') return;
      const hoveredKpi = target.closest(KPI_TOOLTIP_HOST_SELECTOR);
      if (hoveredKpi && !hoveredKpi.classList.contains('is-tooltip-dismissed')) {
        closeAllKpiTooltips(hoveredKpi);
        syncKpiTooltipDirection(hoveredKpi);
      }
    });

    document.body.addEventListener('pointerout', (ev) => {
      const target = ev.target;
      if (!target || typeof target.closest !== 'function') return;
      const hostEl = target.closest(KPI_TOOLTIP_HOST_SELECTOR);
      if (hostEl && (!ev.relatedTarget || !hostEl.contains(ev.relatedTarget))) {
        hostEl.classList.remove('is-tooltip-dismissed');
      }
    });

    document.body.addEventListener('focusin', (ev) => {
      if (!hasFineHoverPointer()) return;
      const target = ev.target;
      if (!target || typeof target.closest !== 'function') return;
      const focusedKpi = target.closest(KPI_TOOLTIP_HOST_SELECTOR);
      if (focusedKpi) {
        focusedKpi.classList.remove('is-tooltip-dismissed');
        syncKpiTooltipDirection(focusedKpi);
      }
    });

    document.body.addEventListener('focusout', (ev) => {
      const target = ev.target;
      if (!target || typeof target.closest !== 'function') return;
      const hostEl = target.closest(KPI_TOOLTIP_HOST_SELECTOR);
      if (
        hostEl &&
        (!ev.relatedTarget || !hostEl.contains(ev.relatedTarget)) &&
        (typeof hostEl.matches !== 'function' || !hostEl.matches(':hover'))
      ) {
        hostEl.classList.remove('is-tooltip-dismissed');
      }
    });

    const btnSyncMoe = document.getElementById('btn-sync-moe-year');
    if (btnSyncMoe) {
      btnSyncMoe.addEventListener('click', async () => {
        try {
          const sy = inferSchoolYearForIso(getReferenceToday());
          await apiSend('POST', `/api/v1/moe-calendar/sync/${sy}`, { force_remote_check: false });
          state.calendarData = await apiGet(`/api/v1/moe-calendar/${sy}`);
          renderCalendarTable();
          renderWorkplaceCalendarTable();
        } catch (err) {
          console.error('MoE calendar sync failed:', err);
        }
      });
    }

    const btnSyncElal = document.getElementById('btn-sync-elal');
    if (btnSyncElal) {
      btnSyncElal.addEventListener('click', async () => {
        try {
          const destCodes = getSelectedDestinationCodes();
          const refIso = getReferenceToday();
          await apiSend('POST', '/api/v1/elal-bonus/sync', {
            destinations: destCodes,
            start_date: refIso,
            end_date: addDaysIso(refIso, 30),
            origin: 'TLV',
            force_refresh: true
          });
          await runVacationSearch();
        } catch (err) {
          console.error('EL AL sync failed:', err);
        }
      });
    }

    const btnCloseCal = document.getElementById('btn-close-calendar');
    if (btnCloseCal) {
      btnCloseCal.addEventListener('click', () => {
        setCalendarVisibility(false);
      });
    }

    const calModalBackdrop = document.getElementById('calendar-modal-backdrop');
    if (calModalBackdrop) {
      calModalBackdrop.addEventListener('click', () => {
        setCalendarVisibility(false);
      });
    }

    document.querySelectorAll('.desktop-nav-btn').forEach((btn) => {
      if (btn.id === 'btn-desktop-menu') return;
      btn.addEventListener('click', () => {
        const zoneId = btn.getAttribute('data-desktop-zone');
        if (!zoneId) {
          setCalendarVisibility(false, { restoreFocus: false });
          return;
        }
        if (zoneId === 'zone-calendar') {
          setDesktopMenuOpen(false);
          setCalendarVisibility(!state.isCalendarVisible, { opener: btn });
          return;
        }
        if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
          window.FVP_M6.closeDedicatedWorkspace();
        }
        setCalendarVisibility(false, { restoreFocus: false });
        document.querySelectorAll('.desktop-nav-btn').forEach((b) => {
          if (b.getAttribute('data-desktop-zone') !== 'zone-calendar') {
            b.classList.remove('active');
          }
        });
        btn.classList.add('active');
        const el = document.getElementById(zoneId);
        if (el) el.scrollIntoView({ behavior: getScrollBehavior() });
      });
    });

    document.querySelectorAll('.mobile-dock-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const dockTab = btn.getAttribute('data-dock-tab');
        if (dockTab === 'search' || dockTab === 'results') {
          if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
            window.FVP_M6.closeDedicatedWorkspace();
          }
          setMobileMoreOpen(false);
          setCalendarVisibility(false, { restoreFocus: false });
          setProfileSheetOpen(false, { restoreFocus: false });
          setSearchFiltersOpen(false);
          setMobileActiveTab(dockTab);
          return;
        }
        const zoneId = btn.getAttribute('data-dock-zone');
        if (!zoneId) return;
        if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
          window.FVP_M6.closeDedicatedWorkspace();
        }
        if (zoneId === 'zone-calendar') {
          setProfileSheetOpen(false, { restoreFocus: false });
          setCalendarVisibility(!state.isCalendarVisible, { opener: btn });
          return;
        }
        if (zoneId === 'zone-profile') {
          setCalendarVisibility(false, { restoreFocus: false });
          setProfileSheetOpen(!state.isProfileSheetOpen, { focusMatmid: false });
          return;
        }
        state.lastActiveMobileZone = zoneId;
        setCalendarVisibility(false, { restoreFocus: false });
        setProfileSheetOpen(false);
        document.querySelectorAll('.mobile-dock-btn').forEach((b) => {
          if (b.getAttribute('data-dock-zone') !== 'zone-calendar') {
            b.classList.remove('active');
          }
        });
        btn.classList.add('active');
        const el = document.getElementById(zoneId);
        if (el) el.scrollIntoView({ behavior: getScrollBehavior(), block: 'start' });
      });
    });

    bindKeyboardViewportGuard();

    document.querySelectorAll('.mobile-nav-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.mobile-nav-btn').forEach((b) => b.classList.remove('active'));
        btn.classList.add('active');
        const zoneId = btn.getAttribute('data-mobile-zone');
        const el = document.getElementById(zoneId);
        if (el) el.scrollIntoView({ behavior: 'smooth' });
      });
    });
  }

  if (typeof window !== 'undefined') {
    window.FVP_BRIDGE = {
      getState: () => state,
      apiGet,
      apiSend,
      getUiDateMode,
      setDateMode,
      setDateWindowMode,
      setSmartPreset,
      setWeekendFlexDays,
      setWeekendTimeframe,
      normalizeDestCodeForUiSelect,
      runFlexibleMonthSearch: (destIata, ym) => {
        if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
          window.FVP_M6.closeDedicatedWorkspace();
        }
        if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.closeAllOverlaysForHome === 'function') {
          window.FVP_BRIDGE.closeAllOverlaysForHome();
        }
        const uiCode = normalizeDestCodeForUiSelect(destIata);
        state.selectedDestinations = uiCode && uiCode !== 'ANYWHERE' ? [uiCode] : [];
        syncNativeSelectFromDestState();
        renderDestinationMultiSelect();
        const parsed = parseYmStr(ym);
        setDateMode('SPECIFIC_DATES');
        if (parsed) {
          const bounds = getMonthBoundsIso(parsed.year, parsed.month0, true);
          state.flexWindowStart = bounds.start;
          state.flexWindowEnd = bounds.end;
        } else {
          ensureDefaultFlexibleRange();
        }
        state.flexWindowGranularity = 'MONTHS';
        clampFlexNightsToWindow();
        setDateWindowMode('FLEXIBLE_RANGE');
        if (typeof window !== 'undefined' && window.innerWidth < 1024) {
          setMobileActiveTab('results');
        }
        return runVacationSearch({ trigger: 'user' });
      },
      runHolidaySearch: (destIata, holidayCode) => {
        if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
          window.FVP_M6.closeDedicatedWorkspace();
        }
        if (window.FVP_BRIDGE && typeof window.FVP_BRIDGE.closeAllOverlaysForHome === 'function') {
          window.FVP_BRIDGE.closeAllOverlaysForHome();
        }
        const uiCode = normalizeDestCodeForUiSelect(destIata);
        state.selectedDestinations = uiCode && uiCode !== 'ANYWHERE' ? [uiCode] : [];
        syncNativeSelectFromDestState();
        renderDestinationMultiSelect();
        setDateMode('HOLIDAY_DIRECT_INTENT');
        const normCode = String(holidayCode || '').trim().toUpperCase();
        if (normCode === 'WEEKEND_GETAWAY') {
          setSmartPreset('WEEKEND_GETAWAY');
        } else if (normCode === 'BEST_YEAR_MAXIMIZER' || !normCode) {
          setSmartPreset('BEST_YEAR_MAXIMIZER');
        } else {
          setSmartPreset('HOLIDAY_PICKER', { holidayCode: normCode });
        }
        if (typeof window !== 'undefined' && window.innerWidth < 1024) {
          setMobileActiveTab('results');
        }
        return runVacationSearch({ trigger: 'user' });
      },
      setAuthPopoverOpen,
      setDesktopMenuOpen,
      setMobileMoreOpen,
      setSearchFiltersOpen,
      openCabinFilter: () => {
        if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
          window.FVP_M6.closeDedicatedWorkspace();
        }
        setMobileActiveTab('search', { scrollTop: false });
        setSearchFiltersOpen(true);
        const panel = document.getElementById('cabin-filter-panel');
        if (panel && typeof panel.scrollIntoView === 'function') {
          panel.scrollIntoView({ block: 'nearest', behavior: getScrollBehavior() });
        }
        const selector = document.getElementById('cabin-filter-selector');
        const targetBtn =
          (selector && selector.querySelector('button.active')) ||
          (selector && selector.querySelector('button'));
        if (targetBtn && typeof targetBtn.focus === 'function') {
          targetBtn.focus();
        }
      },
      setMobileActiveTab,
      syncMobileTabUi,
      closeAllOverlaysForHome: () => {
        if (state.isAuthPopoverOpen) setAuthPopoverOpen(false, { restoreFocus: false });
        setDesktopMenuOpen(false);
        if (state.isMobileMoreOpen) setMobileMoreOpen(false);
        if (state.isSearchFiltersOpen) setSearchFiltersOpen(false);
        if (state.isCalendarVisible) setCalendarVisibility(false, { restoreFocus: false });
        if (state.isProfileSheetOpen) setProfileSheetOpen(false, { restoreFocus: false });
        if (state.isBookingHandoffOpen) closeBookingHandoffModal({ restoreFocus: false });
        if (state.isSharePlanOpen) closeSharePlanModal({ restoreFocus: false });
        if (state.isTuesdayDealOpen) closeTuesdayDealModal({ restoreFocus: false });
        if (window.FVP_FEEDBACK && typeof window.FVP_FEEDBACK.close === 'function') {
          window.FVP_FEEDBACK.close({ restoreFocus: false });
        }
        if (state.isDestPickerOpen) setDestPickerOpen(false);
        closeAllCardMoreMenus(null);
      },
      applyTuesdayDealToSearchForm,
      openTuesdayDealModal,
      closeTuesdayDealModal,
      refreshTuesdayDealStatus: loadTuesdayDealStatus,
      syncProfileStateFromDom,
      getSelectedDestinationCodes,
      runVacationSearch,
      renderProposalCardHtml,
      registerProposal,
      getProposalByKey,
      clearProposalRegistryPrefix,
      resolveProposalFromTrigger,
      resolveBonusDirectionInfo,
      resolveOneWayState,
      addDaysIso,
      formatCardShortDate,
      formatIsoToDdMmYy,
      openSharePlanModal: (proposalOrKey, opts) => {
        const p = typeof proposalOrKey === 'string' ? getProposalByKey(proposalOrKey) : proposalOrKey;
        if (p) openSharePlanModal(p, opts || {});
      },
      openBookingGuide: (proposalOrKey, opts) => {
        const p = typeof proposalOrKey === 'string' ? getProposalByKey(proposalOrKey) : proposalOrKey;
        if (p) openBookingHandoffModal(p, opts || {});
      },
      getDestinationCatalog: () => {
        const sel = document.getElementById('select-destination');
        if (!sel) return [];
        return Array.from(sel.options)
          .filter((o) => o.value && o.value !== 'ANYWHERE')
          .map((o) => {
            const code = String(o.value).trim().toUpperCase();
            return {
              code,
              labelHe: String(o.getAttribute('data-he') || o.textContent || code).trim(),
              labelEn: String(o.getAttribute('data-en') || o.textContent || code).trim(),
              shortHe: formatDestOptionShortName(o, true) || code,
              shortEn: formatDestOptionShortName(o, false) || code,
              icon: DESTINATION_ICONS[code] || '✈️'
            };
          });
      },
      getDestinationIcon: (code) => DESTINATION_ICONS[String(code || '').trim().toUpperCase()] || '✈️',
      formatHolidayOptionLabel: (h, isHe) => formatHolidayOptionLabel(h, isHe),
      getUpcomingHolidaysCatalog: () => {
        const list = Array.isArray(state.upcomingHolidays) ? state.upcomingHolidays : [];
        const filtered = list.filter((h) => h && h.holiday_code && h.holiday_code !== 'BEST_YEAR_MAXIMIZER');
        if (filtered.length > 0) return filtered;
        const sel = document.getElementById('select-direct-holiday');
        if (!sel) return [];
        return Array.from(sel.options)
          .filter((o) => o.value && o.value !== 'BEST_YEAR_MAXIMIZER')
          .map((o) => ({
            holiday_code: o.value,
            target_year: Number(o.dataset.year || 2027),
            label_he: String(o.getAttribute('data-he') || o.textContent || o.value).trim(),
            label_en: String(o.getAttribute('data-en') || o.textContent || o.value).trim(),
            days: Number(o.dataset.days || 0)
          }));
      },
      getSeatedPassengersSummary: () =>
        buildHouseholdPassengerSummary(state.profile, null, state.locale === 'he'),
      getCurrentSearchCriteria: () => {
        const holSel = document.getElementById('select-direct-holiday');
        const holOpt = holSel && holSel.selectedOptions && holSel.selectedOptions[0];
        return {
          dateSelectionMode: state.dateSelectionMode,
          dateWindowMode: state.dateWindowMode,
          flexWindowStart: state.flexWindowStart,
          flexWindowEnd: state.flexWindowEnd,
          flexMinNights: state.flexMinNights,
          flexMaxNights: state.flexMaxNights,
          smartPreset: state.smartPreset,
          weekendFlexDays: state.weekendFlexDays,
          uiDateMode: getUiDateMode(),
          searchDirection: state.searchDirection,
          destinationIatas: getSelectedDestinationCodes(),
          holidayCode:
            state.smartPreset === 'WEEKEND_GETAWAY'
              ? 'WEEKEND_GETAWAY'
              : ((holSel && holSel.value) || null),
          targetYear: Number((holOpt && holOpt.dataset && holOpt.dataset.year) || 0) || null,
          departureDate: (document.getElementById('input-dep-date') || {}).value || null,
          returnDate: (document.getElementById('input-ret-date') || {}).value || null,
          minNights: Number((document.getElementById('input-min-nights') || {}).value || 4),
          maxNights: Number((document.getElementById('input-max-nights') || {}).value || 7),
          preferredCabins: normalizeSelectedCabins(state.selectedCabins),
          lastSearchQuery: state.lastSearchQuery || null,
          zeroBonusAlertSuggestion: state.zeroBonusAlertSuggestion || null
        };
      },
      setSelectedCabins: (cabins) => {
        applyCabinFilterForProgrammaticSearch(cabins);
      },
      applySearchFromHuntOrMatch: (params) => {
        const p = params || {};
        if (state.isDateRangePickerOpen) {
          closeDateRangePicker({ restoreFocus: false });
        }
        if (window.FVP_M6 && typeof window.FVP_M6.closeDedicatedWorkspace === 'function') {
          window.FVP_M6.closeDedicatedWorkspace();
        }
        if (Array.isArray(p.destination_iatas) && p.destination_iatas.length > 0) {
          state.selectedDestinations = p.destination_iatas
            .map((c) => String(c).trim().toUpperCase())
            .filter((c) => c && c !== 'ANYWHERE');
          syncNativeSelectFromDestState();
          renderDestinationMultiSelect();
        } else if (p.destination_iata) {
          state.selectedDestinations = [String(p.destination_iata).trim().toUpperCase()];
          syncNativeSelectFromDestState();
          renderDestinationMultiSelect();
        }
        const matchDirU = String(p.match_direction || '').trim().toUpperCase();
        if (
          (matchDirU === 'OUTBOUND_ONLY' || matchDirU === 'INBOUND_ONLY') &&
          (p.departure_date || p.return_date)
        ) {
          const rawDep = p.departure_date ? String(p.departure_date).slice(0, 10) : '';
          const rawRet = p.return_date ? String(p.return_date).slice(0, 10) : '';
          const anchorIso =
            matchDirU === 'INBOUND_ONLY' ? (rawRet || rawDep) : (rawDep || rawRet);
          let owDepIso = anchorIso;
          let owRetIso = anchorIso;
          if (
            drpIsIso(rawDep) &&
            drpIsIso(rawRet) &&
            rawRet >= rawDep &&
            drpDiffDays(rawDep, rawRet) + 1 <= MAX_ONE_WAY_WINDOW_DAYS
          ) {
            owDepIso = rawDep;
            owRetIso = rawRet;
          }
          setDateMode('ONE_WAY_SEARCH', { direction: matchDirU });
          const depEl = document.getElementById('input-dep-date');
          const retEl = document.getElementById('input-ret-date');
          if (depEl) depEl.value = owDepIso;
          if (retEl) retEl.value = owRetIso;
          const spanDiff = drpIsIso(owDepIso) && drpIsIso(owRetIso) ? drpDiffDays(owDepIso, owRetIso) : 0;
          const bridgeTarget =
            spanDiff > 0 ? addDaysIso(owDepIso, Math.floor(spanDiff / 2)) : owDepIso;
          const bridgeFlex =
            spanDiff === 0
              ? 0
              : (spanDiff === 2 ? 1 : (spanDiff === 6 ? 3 : (spanDiff === 14 ? 7 : state.oneWayFlexDays)));
          state.oneWayTargetDate = bridgeTarget;
          state.oneWayFlexDays = normalizeOneWayFlexDays(bridgeFlex);
          state.savedOneWayDates = {
            target: bridgeTarget,
            flex: state.oneWayFlexDays,
            dep: owDepIso,
            ret: owRetIso
          };
          syncOneWayFlexButtons();
          syncDateRangeTriggers();
          persistOneWayUiState();
          applyCabinFilterForProgrammaticSearch(p.preferred_cabins);
          return runVacationSearch({ preserveHunterAttribution: Boolean(p.from_hunter_alert_id) });
        }
        if (p.date_selection_mode === 'HOLIDAY_DIRECT_INTENT' && p.holiday_code) {
          setDateMode('HOLIDAY_DIRECT_INTENT');
          const normHol = String(p.holiday_code).trim().toUpperCase();
          if (normHol === 'WEEKEND_GETAWAY') {
            setSmartPreset('WEEKEND_GETAWAY');
          } else if (normHol === 'BEST_YEAR_MAXIMIZER') {
            setSmartPreset('BEST_YEAR_MAXIMIZER');
          } else {
            setSmartPreset('HOLIDAY_PICKER', { holidayCode: normHol });
          }
          if (p.min_trip_nights) {
            const minEl = document.getElementById('input-min-nights');
            if (minEl) minEl.value = String(p.min_trip_nights);
          }
          if (p.max_trip_nights) {
            const maxEl = document.getElementById('input-max-nights');
            if (maxEl) maxEl.value = String(p.max_trip_nights);
          }
        } else if (
          String(p.date_window_mode || '').trim().toUpperCase() === 'FLEXIBLE_RANGE' &&
          (p.window_start_date || p.departure_date) &&
          (p.window_end_date || p.return_date)
        ) {
          setDateMode('SPECIFIC_DATES');
          state.flexWindowStart = String(p.window_start_date || p.departure_date).slice(0, 10);
          state.flexWindowEnd = String(p.window_end_date || p.return_date).slice(0, 10);
          if (p.min_trip_nights) state.flexMinNights = Number(p.min_trip_nights);
          if (p.max_trip_nights) state.flexMaxNights = Number(p.max_trip_nights);
          state.flexDurationPreset = 'CUSTOM';
          Object.keys(FLEX_DURATION_PRESETS).forEach((k) => {
            if (
              FLEX_DURATION_PRESETS[k][0] === state.flexMinNights &&
              FLEX_DURATION_PRESETS[k][1] === state.flexMaxNights
            ) {
              state.flexDurationPreset = k;
            }
          });
          setDateWindowMode('FLEXIBLE_RANGE');
        } else if (p.departure_date && p.return_date) {
          setDateMode('SPECIFIC_DATES');
          setDateWindowMode('EXACT');
          const depEl = document.getElementById('input-dep-date');
          const retEl = document.getElementById('input-ret-date');
          const flexEl = document.getElementById('input-flex-days');
          const depIso = String(p.departure_date).slice(0, 10);
          let retIso = String(p.return_date).slice(0, 10);
          if (depIso && retIso && retIso <= depIso) {
            retIso = addDaysIso(depIso, 1);
          }
          if (depEl) depEl.value = depIso;
          if (retEl) retEl.value = retIso;
          if (flexEl && p.flex_days !== undefined) {
            flexEl.value = String(p.flex_days);
            syncDateFlexPresetsUi();
          }
          syncDateRangeTriggers();
        } else if (p.departure_date || p.return_date) {
          setDateMode('SPECIFIC_DATES');
          const depEl = document.getElementById('input-dep-date');
          const retEl = document.getElementById('input-ret-date');
          const flexEl = document.getElementById('input-flex-days');
          const todayIso = getReferenceToday();
          let retIso = p.return_date
            ? String(p.return_date).slice(0, 10)
            : addDaysIso(String(p.departure_date).slice(0, 10), 5);
          let depIso = p.departure_date
            ? String(p.departure_date).slice(0, 10)
            : addDaysIso(retIso, -5);
          if (!p.departure_date && retIso) {
            const clampedDep = depIso && depIso >= todayIso ? depIso : todayIso;
            depIso = clampedDep > retIso ? retIso : clampedDep;
          }
          if (depIso && retIso && retIso <= depIso) {
            retIso = addDaysIso(depIso, 1);
          }
          if (depEl) depEl.value = depIso;
          if (retEl) retEl.value = retIso;
          if (flexEl && p.flex_days !== undefined) {
            flexEl.value = String(p.flex_days);
            syncDateFlexPresetsUi();
          }
          syncDateRangeTriggers();
        }
        applyCabinFilterForProgrammaticSearch(p.preferred_cabins);
        return runVacationSearch({ preserveHunterAttribution: Boolean(p.from_hunter_alert_id) });
      },
      applyEmailDeepLinkFromLocation,
      renderMarketingControls,
      renderAdminBonusSync,
      setAdminBonusSync: (syncObj) => {
        if (syncObj && typeof syncObj === 'object') {
          state.adminBonusSync = syncObj;
        }
        renderAdminBonusSync();
      },
      selectSingleDestinationAndSearch: (code) => {
        if (!code) return;
        state.selectedDestinations = [String(code).toUpperCase()];
        syncNativeSelectFromDestState();
        renderDestinationMultiSelect();
        runVacationSearch();
      }
    };
    window.__fvpSetReferenceDate = async function (isoDate) {
      window.__FVP_REFERENCE_DATE__ = isoDate;
      state.userSelectedHoliday = false;
      state.userEditedMaxNights = false;
      state.userEditedMinNights = false;
      state.userEditedManualDates = false;
      await loadInitialData();
    };
  }

  document.addEventListener('DOMContentLoaded', () => {
    bindEvents();
    loadInitialData();
    if ('serviceWorker' in navigator) {
      navigator.serviceWorker.register('/sw.js').catch(() => {});
    }
  });
})();
