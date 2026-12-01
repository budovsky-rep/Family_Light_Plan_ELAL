# ‏תשתית בדיקות E2E: שיפורי הייצור ב־`family_vacation_planner` (`R1–R5`)

## ‏פילוסופיית הבדיקות (`Test Philosophy`)
- ‏**קופסה אטומה וממוקדת דרישות (Opaque-Box, Requirement-Driven)**: כל בדיקה נגזרת ישירות מ־`ORIGINAL_REQUEST.md` ומחוזי הממשק החיצוניים (HTTP API, DOM, גאומטריית דפדפן וצילומי מסך) ב־`PROJECT.md`, ללא תלות במימוש פנימי של מודולי השרת או הלקוח וללא קריאה למתודות פרטיות.
- ‏**מתודולוגיית תכנון 4 שכבות (4-Tier Methodology)**: חלוקת מחלקות שקילות (`Category-Partition`, Tier 1), ניתוח ערכי גבול ומקרי פינה (`Boundary Value Analysis`, Tier 2), בדיקות קומבינטוריות זוגיות (`Pairwise Combinatorial Testing`, Tier 3), ותרחישי עבודה אמיתיים בדפדפן Headless Chrome CDP כולל 10 צילומי מסך לאישור המשתמש (`Real-World Workload Testing`, Tier 4).
- ‏**בידוד והיגיינה מוחלטים**: שימוש חוזר לקריאה-בלבד ברתמת `tests/e2e/m7_upgrade/harness.py` (`M7TestEnv`, `EnvGuard`, `ChromeCDPSession`), עבודה מול מסד נתונים SQLite זמני ומבודד בכל בדיקה, אפס נגיעה ב־`data/vacation_planner.db`, אפס תהליכי Chrome יתומים (`killpg SIGKILL`), ו־`0` מחלקות `unittest.TestCase` למניעת כל השפעה על `tests/e2e/run_e2e.py`.
- ‏**בדיקתיות פרוגרסיבית וחסונה**: כל שכבה מאמתת ערוצים פשוטים תחילה (HTTP/JSON וגבולות), וכוללת בדיקות שליליות לאימות דחייה חיננית, מניעת זליגת מידע אדמין, מניעת חיתוך במובייל, ואפס שגיאות קונסול.

---

## ‏מצאי פיצ'רים (`Feature Inventory` — `N = 6`)

| # | ‏תחום פיצ'ר (`Feature Area`) | ‏מקור (`Requirement`) | ‏Tier 1 | ‏Tier 2 | ‏Tier 3 |
|---|---|---|:---:|:---:|:---:|
| 1 | ‏**F1**: דה-דופליקציה לפי 6-tuple ו־`alternative_strategies` | `ORIGINAL_REQUEST` R1 / `PROJECT.md` §1 | ≥5 (6) | ≥5 (6) | ✓ |
| 2 | ‏**F2**: חותמת "עודכן לאחרונה" והתראת התיישנות (API + UI + אפס זליגת אדמין) | `ORIGINAL_REQUEST` R2 / `PROJECT.md` §2, §4 | ≥5 (6) | ≥5 (6) | ✓ |
| 3 | ‏**F3**: כפתור הזמנה כנה ומודאל מדריך ההזמנה (העתקה בקליק + `https://www.elal.com`) | `ORIGINAL_REQUEST` R2 / `PROJECT.md` §4 | ≥5 (5) | ≥5 (5) | ✓ |
| 4 | ‏**F4**: נוסחת `CTOS` במצב `ANY`, `ctos_breakdown`, `kpi-tooltip` עם `ⓘ`, וסמנטיקת אקלים (`STYLE_MISMATCH` / `MISSING_DATA`) | `ORIGINAL_REQUEST` R3 / `PROJECT.md` §3, §4 | ≥5 (6) | ≥5 (6) | ✓ |
| 5 | ‏**F5**: הצמדת תפריטים לשמאל (`.desktop-zone-nav`, `#zone-calendar`, `#m6-overlay-root .m6-modal`) וחזרה ברורה לחיפוש מתוך מועדפים וצייד בונוסים | `ORIGINAL_REQUEST` R4 / `PROJECT.md` §4 | ≥5 (5) | ≥5 (5) | ✓ |
| 6 | ‏**F6**: אינטגריטי רספונסיבי (`1440×900`, `768×1024`, `390×844`, `360×800`), `RTL`/`LTR`, עקרונות `/frontend-design`, `sw.js v5`, ו־10 צילומי אישור PNG | `ORIGINAL_REQUEST` R5 / `PROJECT.md` §4, §5 | ≥5 (5) | ≥5 (5) | ✓ |

---

## ‏ארכיטקטורת הבדיקות (`Test Architecture`)

- ‏**מנוע הרצה (Test Runner)**: `pytest` (`python3 -m pytest -q tests/e2e/prod_improvements/`). להפקת 10 צילומי האישור יש להגדיר את משתנה הסביבה `FVP_E2E_SCREENSHOT_DIR`:
  ```bash
  FVP_E2E_SCREENSHOT_DIR=/usr/local/google/home/yonibudovsky/.gemini/jetski/brain/f696dec1-1524-4e4c-a172-374fd36a616e/scratch/screenshots \
    python3 -m pytest -q tests/e2e/prod_improvements/
  ```
- ‏**סמנטיקת הצלחה/כישלון (Pass/Fail Semantics)**: קוד יציאה `0` כאשר 100% מהבדיקות עוברות ללא `xfail`/`skip` פיקטיביים, ללא שגיאות JS בקונסול, ללא גלישה אופקית (`scrollWidth <= innerWidth + 1`), ללא שינוי ב־`data/vacation_planner.db`, ועם הפקת כל 10 קבצי ה־PNG התקינים כאשר `FVP_E2E_SCREENSHOT_DIR` מוגדר.
- ‏**אי-התנגשות עם `tests/e2e/run_e2e.py`**: שימוש בפונקציות `pytest` טהורות בלבד (`0` מחלקות `unittest.TestCase`), כך ש־`unittest.TestLoader().discover("tests/e2e", pattern="test_*.py")` ממשיך לגלות בדיוק את `400` בדיקות המורשת ללא שינוי.
- ‏**פורמט מקרי הבדיקה ועזרים (Fixtures & Seeding)**:
  - ‏שימוש חוזר לקריאה-בלבד ב־`tests/e2e/m7_upgrade/harness.py` (`M7TestEnv`, `EnvGuard`, `ChromeCDPSession`, `CLEAN_DEP`, `CLEAN_RET`).
  - ‏עזרי זריעה דטרמיניסטיים ב־`tests/e2e/prod_improvements/helpers.py`:
    - ‏הזדקנות מאגר דטרמיניסטית על `elal_bonus_availability` (`fetched_at`, `expires_at`) ב־DB הזמני עבור בדיקות `2h`, `35.9h`, `36.1h`, `48h`, `52h`, `72h`, מאגר ריק ושורות פגות תוקף.
    - ‏זריעה ישירה של יעד לא-מקוטלג (`"ZZZ"`) ל־`elal_bonus_availability` ב־SQLite הזמני (מאחר ש־`POST /api/v1/elal-bonus/sync` מדלג בשקט על יעדים מחוץ ל־`DESTINATION_CATALOG`).
    - ‏סורק רקורסיבי של 27 מפתחות `get_bonus_sync_diagnostics()` לאימות אפס זליגת אדמין בכל 5 נקודות הקצה הציבוריות.
    - ‏עזרי CDP מקומיים מעל `browser.call(...)` (ללא שינוי `harness.py`): הפעלת Clipboard אמיתית (`Page.bringToFront` + `Emulation.setFocusEmulationEnabled(true)` + `Browser.grantPermissions(["clipboardReadWrite", "clipboardSanitizedWrite"])`), מקש `Space` (`vk=32`), Hover (`mouseMoved`), Touch (`Emulation.setTouchEmulationEnabled`), וייצוב פונטים/פריסה (`document.fonts.ready` + 2× `requestAnimationFrame`).
- ‏**מבנה התיקייה (`Directory Layout`)**:
  ```text
  tests/e2e/prod_improvements/
  ├── __init__.py
  ├── helpers.py                     # עזרי Seeding (R1–R3), עזרי CDP, בדיקת זליגת אדמין וגאומטריה
  ├── test_prod_tier1_features.py    # Tier 1: כיסוי פיצ'רים מבודד (>= 5 לכל F1–F6)
  ├── test_prod_tier2_boundaries.py  # Tier 2: גבולות, מקרי פינה ושלילי (>= 5 לכל F1–F6)
  ├── test_prod_tier3_pairwise.py    # Tier 3: שילובים זוגיים חוצי-פיצ'רים (>= 10 תרחישים)
  └── test_prod_tier4_browser.py     # Tier 4: תרחישי דפדפן Chrome CDP מלאים + 10 צילומי PNG
  ```

---

## ‏תרחישי עבודה אמיתיים — שכבה 4 (`Real-World Application Scenarios — Tier 4`)

| # | ‏תרחיש (`Scenario`) | ‏פיצ'רים נבדקים | ‏מורכבות | ‏צילומי PNG מופקים (`FVP_E2E_SCREENSHOT_DIR`) |
|---|---|---|---|---|
| 1 | ‏חיפוש משפחה (4 נוסעים) במאגר עדכני (`1440×900`): דה-דופליקציה עם `alternative_strategies`, פס "עודכן לאחרונה" עדכני, ציוני ⭐ מובחנים ב־`ANY`, כפתור הזמנה כנה, וניווט מוצמד לשמאל | F1, F2, F3, F4, F5, F6 | High | `01_desktop_search_dedup_fresh.png` |
| 2 | ‏התיישנות מאגר (`age = 52h > 36h`) בדסקטופ (`1440×900`): באנר אזהרת `role="alert"` בולט מעל התוצאות עם מועד עדכון ממשי | F2, F6 | Medium | `02_desktop_stale_warning.png` |
| 3 | ‏זרימת הזמנה מלאה והעתקת טיסות בדסקטופ (`1440×900`): לחיצה על כפתור ההזמנה הכנה, פתיחת `#booking-handoff-modal`, העתקה בקליק (`✓ הועתק!` + `navigator.clipboard.readText()`), קישור נקי ל־`https://www.elal.com`, ו־4 דרכי סגירה | F3, F6 | High | `03_desktop_booking_modal_copied.png` |
| 4 | ‏חקירת פירוט ציון `CTOS` אינטראקטיבי בדסקטופ (`1440×900`) ובמובייל מגע (`390×844`): hover, focus, Enter/Space, click/tap, `Escape`, outside-click ו־viewport clamping ב־RTL | F4, F6 | High | `04_desktop_ctos_tooltip.png`, `05_mobile_ctos_tooltip.png` |
| 5 | ‏פילטר סגנון עונתי (`SNOW_AND_SKI`) עם יעד חם (`DXB`) + יעד ללא נתוני אקלים (`ZZZ`) בדסקטופ (`1440×900`): תווית `"לא מתאים לסקי"`, אפס `"0/100"`, והשמטת תגית אקלים עבור `"ZZZ"` | F4, F6 | High | `06_desktop_climate_mismatch_and_missing.png` |
| 6 | ‏ניווט צד-שמאל וזרימות Workspace מלאות בדסקטופ (`1440×900`): לוח חופשות `#zone-calendar` מוצמד לשמאל, מועדפים מאוכלסים (`/?view=favorites`) וצייד בונוסים עם התאמה חיה (`/?view=hunter`), חזרה ברורה דרך `#m6-btn-back-to-search` / `#btn-header-back-to-search` / `#header-brand`, ושימור תוצאות החיפוש | F5, F6 | High | `07_desktop_calendar_left_aligned.png`, `08_desktop_favorites_back_to_search.png`, `09_desktop_hunter_back_to_search.png` |
| 7 | ‏רספונסיביות מובייל, טאבלט ו־`360×800` + דו-לשוניות (`he` RTL / `en` LTR): מודאל הזמנה כ־bottom sheet ב־`390×844` וב־`360×800` (אפס חיתוך, אינווריאנט `cheatsheet` ללא גלילה), `.mobile-thumb-dock` בשורה אחת, טאבלט `768×1024`, ומעבר שפה `LTR` | F3, F5, F6 | High | `10_mobile_booking_modal_and_nav.png` |

---

## ‏ספי כיסוי מינימליים (`Coverage Thresholds` — `N = 6`)
- ‏**Tier 1 (כיסוי פיצ'רים מבודד)**: `≥ 5` בדיקות לכל תחום פיצ'ר (`≥ 30` בדיקות מינימום; יעד: `33` בדיקות).
- ‏**Tier 2 (גבולות, פינות ובדיקות שליליות)**: `≥ 5` בדיקות לכל תחום פיצ'ר (`≥ 30` בדיקות מינימום; יעד: `33` בדיקות).
- ‏**Tier 3 (שילובים זוגיים)**: `≥ 6` תרחישי אינטראקציה חוצי-פיצ'רים (יעד: `10` תרחישים המכסים את כל זוגות הליבה).
- ‏**Tier 4 (תרחישי דפדפן אמיתיים + צילומי מסך)**: `≥ max(5, 6 ÷ 2) = 5` תרחישי עבודה מלאים (יעד: `7` תרחישי Chrome CDP מלאים המפיקים את כל `10` צילומי ה־PNG הנדרשים).
- ‏**סף כולל מינימלי**: `≥ 71` בדיקות `pytest` קופסה-אטומה (יעד: `~83` בדיקות).
