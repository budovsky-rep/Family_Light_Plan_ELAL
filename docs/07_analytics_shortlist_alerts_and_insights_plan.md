# ‏תוכנית טכנית ואפיון עיצוב UI/UX: אנליטיקס שימוש ראשון-צד, חופשות מועדפות שמורות, התראות מייל על מושבי בונוס ותובנות נתונים למשתמשים (`M6`)

‏**סטטוס המסמך**: ארכיטקטורה טכנית ואפיון עיצוב UI/UX מוכנים לייצור (תוצר תכנון בלבד — אפס קבצי אפליקציה קיימים שונו)  
‏**אפליקציית היעד**: `family_vacation_planner` (`breezyflights.com`)  
‏**מסמכים נלווים**: `APPLICATION_PLAN.md`, `docs/01_architecture_and_tech_stack.md` – `docs/06_gmail_auth_and_privacy_architecture.md`  
‏**תקן עיצוב UI/UX**: מעוגן במתודולוגיית `/frontend-design` ובארגונומיית עברית RTL (`dir="rtl"`, `lang="he"`)  

---

## ‏תוכן עניינים

1. ‏[תקציר מנהלים ועיגון במערכת הקיימת (R1)](#1-תקציר-מנהלים-ועיגון-במערכת-הקיימת-r1)
2. ‏[תכנון סכמת מסד הנתונים SQLite התואמת (R2, R3, R4)](#2-תכנון-סכמת-מסד-הנתונים-sqlite-התואמת-r2-r3-r4)
3. ‏[אנליטיקס ראשון-צד בצד השרת ודשבורד אדמין פרטי (R2)](#3-אנליטיקס-ראשון-צד-בצד-השרת-ודשבורד-אדמין-פרטי-r2)
4. ‏[חופשות מועדפות שמורות (`Shortlist`) והמשכיות ללא אובדן נתונים מאורח למחובר (R3 חלק א׳)](#4-חופשות-מועדפות-שמורות-shortlist-והמשכיות-ללא-אובדן-נתונים-מאורח-למחובר-r3-חלק-א)
5. ‏[התראות מייל על מושבי בונוס ("צייד כרטיסי בונוס", `saved_alerts`) (R3 חלק ב׳)](#5-התראות-מייל-על-מושבי-בונוס-צייד-כרטיסי-בונוס-saved_alerts-r3-חלק-ב)
6. ‏[תצוגת תובנות נתונים למשתמשים ("תובנות וזמינות") (R4)](#6-תצוגת-תובנות-נתונים-למשתמשים-תובנות-וזמינות-r4)
7. ‏[אפיון עיצוב UI/UX לפי `/frontend-design` ו-Hebrew RTL (R5)](#7-אפיון-עיצוב-uiux-לפי-frontend-design-ו-hebrew-rtl-r5)
8. ‏[מפת דרכים מדורגת למימוש, אימות ופריסה לייצור](#8-מפת-דרכים-מדורגת-למימוש-אימות-ופריסה-לייצור)

---

## ‏1. תקציר מנהלים ועיגון במערכת הקיימת (R1)

### ‏1.1 מטרה אסטרטגית

‏אבן הדרך `M6` הופכת את `family_vacation_planner` (`breezyflights.com`) מכלי חיפוש חופשות חסר-מצב (stateless) ל**מלווה תכנון מדיד, עתיר-שימור ומבוסס-חשבונות**, תוך שמירה קפדנית על **סביבת הריצה נטולת התלויות (zero-dependency)** של המאגר, על **עמדת הפרטיות תחילה (privacy-first)**, ועל הזהות החזותית של **TLV Terminal 3 Skylight & Mediterranean Flight-Deck**:

1. ‏**אנליטיקס שימוש ראשון-צד ודשבורד אדמין לבעלים בלבד (R2)**: טלמטריית SQLite שומרת-פרטיות בצד השרת עם גיבוב מבקר יומי מסוג HMAC המומלח במפתח CSPRNG יומי (`visitor_day_hash`), אפס אחסון של כתובות IP גולמיות, אפס סקריפטי מעקב של צד שלישי, אפס עוגיות אנליטיקס (ללא צורך בבאנר הסכמה לעוגיות), וקונסולת `/admin/analytics` פרטית הנגישה אך ורק לחשבון ה-Gmail המאומת של בעלי האתר באמצעות `GoogleOAuthService.require_admin()` הקיים.
2. ‏**חופשות מועדפות שמורות (`Shortlist` / `saved_proposals`) והמשכיות ללא אובדן נתונים מאורח למחובר (R3 חלק א׳)**: הצעות שמורות בגישת תמונת-מצב תחילה (Snapshot-first) עם הערות מוטמעות קצרות, השוואה זה לצד זה של 2–4 חופשות, קישורי שיתוף לבני/בנות זוג הניתנים לביטול ללא צורך בהתחברות (`/share/<token>`), סיכומי מייל מרובי-הצעות (תוך שימוש חוזר ב-`ShareEmailService`), ומנגנון העברת כוונה משודרג מבוסס `sessionStorage` (`fvp_pending_oauth_intent_v2`) כך שאורחים המתחברים עם Gmail לעולם אינם מאבדים את החיפוש הפעיל או את החופשה שבחרו.
3. ‏**התראות מייל על מושבי בונוס ("צייד כרטיסי בונוס", `saved_alerts`) (R3 חלק ב׳)**: רשימות מעקב מקושרות-חשבון המגובות ב-Gmail מאומת ובהסכמה מפורשת של `notifications_enabled`, טריגר מוטמע בחיפוש עם 0 מושבי בונוס (`zero_bonus_alert_suggestion`), לוגיקת התאמה למגבלת ה-`2+` מושבים של אל על ולמחלקות מפוצלות (split-cabin), הערכה מונעת-אירועים לאחר סנכרון (השהיה של `<5s`) לצד סריקת ביטחון כל 30 דקות באמצעות `systemd`, הסרה מהרשימה בלחיצה אחת לפי RFC 8058, ושליחת SMTP בספרייה הסטנדרטית בלבד.
4. ‏**תובנות נתונים למשתמשים ("תובנות וזמינות") (R4)**: חוויה היברידית המשלבת תצוגת `/insights` ייעודית (מטריצת ביקוש ומחסור של 12 חודשים לחגי ישראל, טבלת היעדים שאוזלים הכי מהר, וחלונות הזדמנות) עם מיקרו-אותות שקטים בתוך תוצאות החיפוש, תחת הגנת k-anonymity של `k >= 10` וגיבוי שקוף מבוסס מלאי חי כבר מהיום הראשון.
5. ‏**חוויית משתמש מלוכדת לפי `/frontend-design` ועברית RTL (R5)**: אפיון חזותי ברמת סטודיו המרחיב את אסימוני העיצוב הקיימים ואת ארכיטקטורת ה-PWA נטולת הבנייה (Vanilla HTML/CSS/ES6+) עם גרפים מובנים ב-`<svg>` + CSS Grid וארגונומיית RTL/BiDi קפדנית.

### ‏1.2 מחסנית הריצה הקיימת המאומתת וגבול הפריסה

‏כל החלטה ארכיטקטונית בתוכנית זו כפופה למחסנית הריצה המאומתת בייצור ומותאמת אליה:

| שכבה | מימוש מאומת במאגר | אילוצים תפעוליים עבור M6 |
|---|---|---|
| **סביבת ריצה בצד השרת (Backend)** | Python 3.13 טהור בספרייה הסטנדרטית + `PyYAML>=6.0.1` (`requirements.txt:1`, `Dockerfile:1-20`) | אפס חבילות Python חדשות של צד שלישי (ללא FastAPI, Celery, Redis, APScheduler או ערכות SMTP חיצוניות). |
| **שרת HTTP ונתב** | `ThreadingHTTPServer` בקובץ `backend/app/main.py:425`, נתב REST בשם `VacationPlannerAPIRouter` בקובץ `backend/app/api/v1/endpoints.py`, וכלי CLI בשם `plan-vacation` בקובץ `backend/app/cli/main.py` | יש להוסיף `do_PATCH` + שיטת CORS מסוג `PATCH`, להעביר את `self.client_address[0]` (`remote_addr`) אל `router.dispatch()`, ולהוסיף נתיבי HTML מפורשים עבור `/admin/analytics`, `/insights` ו-`/share/<token>`. |
| **מסד נתונים** | SQLite `3.54.1` במצב WAL (`PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON; PRAGMA busy_timeout = 30000;`) בניהול `SQLiteRepository` (`backend/app/storage_cache/repository.py:93-155`) עם `threading.RLock()` | קובצי הסכמה `backend/app/storage_cache/schema.sql` ו-`backend/app/db/schema.sql` זהים בית-מול-בית (כיום 11 טבלאות). טבלאות חדשות חייבות להרחיב את שני הקבצים באופן זהה, לעדכן את `expected_tables` ב-`repository.py:180-192`, ולעדכן 4 קובצי בדיקות המאמתים `tables_count == 11`. |
| **אימות ואדמין** | Google OAuth 2.0 / OIDC PKCE `S256` בספרייה הסטנדרטית בלבד בקובץ `backend/app/auth_service.py` (`__Host-fvp_session`, תוקף של 14 ימים, `OAUTH_STATE_TTL_SECONDS = 600`, `sanitize_return_to()`, `require_admin()` המגובה ב-`VACATION_PLANNER_ADMIN_EMAILS` / `DEFAULT_ADMIN_EMAIL_SHA256S`, `users.notifications_enabled` + `PUT /api/v1/auth/notifications`) | שימוש חוזר מדויק ב-`require_admin()` עבור `/admin/analytics` ו-`/api/v1/admin/analytics/*`. שימוש חוזר ב-`verify_csrf()` בכל נקודות הקצה המשנות מצב. שימוש חוזר ב-`email_verified == 1` וב-`notifications_enabled` עבור התראות. |
| **תעבורת דוא"ל** | `smtplib` מהספרייה הסטנדרטית (`STARTTLS`/`SMTPS`) + תבניות HTML דו-לשוניות RTL/LTR + מגביל קצב של `10/hr` + תיבת יציאה לבדיקות בנעילה משולשת `SMTP_TEST_MODE=1` + גיבוי Gmail Compose בקובץ `backend/app/share_email_service.py` | חילוץ `EmailTransport` משותף מתוך `ShareEmailService`; שימוש חוזר במשתני הסביבה הקיימים של SMTP מתוך `/etc/family_vacation_planner/auth.env` (`SMTP_HOST`, `SMTP_PORT`, `SMTP_USE_TLS`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL`, `SMTP_FROM_NAME`) ללא שום תלות חדשה. |
| **סביבת ריצה בצד הלקוח (Frontend)** | PWA ב-Vanilla HTML/CSS/ES6+ ללא שלב בנייה (`frontend/index.html`, `frontend/src/styles/app.css`, `frontend/src/app.js`, `frontend/public/sw.js`) | ללא npm/bundler/React/Chart.js בזמן ריצה. כל הגרפים משתמשים ב-`<svg>` מוטמע + CSS Grid. יש לקדם את `frontend/public/sw.js` (`CACHE_NAME = 'family-vacation-planner-v3'`) ל-`v4` ולהחריג את `/admin/` ואת `/share/` (בנוסף ל-`/api/`) מ-`CacheStorage`. |
| **שרת ייצור (ראשי)** | מכונת Debian 12 GCE VM (`family-vacation-planner-vm`, `zone=me-west1-a`, `deploy_argolis_gcp.sh:52-165`), שירות `systemd` (`family-vacation-planner.service`) המאזין ל-`127.0.0.1:8080`, פרוקסי הפוך Caddy HTTPS המגדיר `X-Forwarded-For`/`X-Forwarded-Proto`/`X-Forwarded-Host`, מסד נתונים SQLite מתמיד ב-`/opt/family_vacation_planner/data/vacation_planner.db`, וסודות ב-`/etc/family_vacation_planner/auth.env` (`0600`) | אידיאלי עבור אנליטיקס SQLite מתמיד, רשימות שמורים, התראות, תהליכוני רקע (daemon threads) בתוך התהליך לאחר סנכרון, וטיימרים של `systemd` (`.timer`) בדביאן לסריקות ביטחון (`plan-vacation check-alerts`, `plan-vacation rollup-insights`). |
| **סייג Cloud Run (משני)** | הקובץ `deploy_argolis_gcp.sh:34-50` תומך בפריסה אופציונלית ב-Cloud Run | **גבול תפעולי**: מערכת הקבצים המקומית ב-Cloud Run (`/app/data/vacation_planner.db`) היא ארעית בין הפעלות מחדש של קונטיינרים והתרחבות אופקית (scale-out). אנליטיקס מתמיד, רשימות שמורים, התראות וטיימרי `systemd` דורשים את מארח ה-**GCE VM** המתמיד. אם Cloud Run יקודם אי פעם להיות הסביבה הראשית, יש לצמד את SQLite ל-Litestream/GCS או לבצע מיגרציה ל-Cloud SQL + טריגרי HTTP של Cloud Scheduler. |

### ‏1.3 מצאי מאומת של נכסי המאגר הקיימים המוזכרים בתוכנית

#### ‏א. קבצים קיימים המוזכרים בתוכנית זו

| נתיב קובץ | תפקיד במערכת הקיימת | נקודת שילוב ב-M6 |
|---|---|---|
| `backend/app/main.py` | `ThreadingHTTPServer`, `VacationPlannerTestClient`, הגשת קבצים סטטיים (`serve_static_asset:50-107`), בקרת מטמון `is_private` (`305-325`), `_read_json_body()` (`339-350`), מטפלי פעולות HTTP (`355-420`) | הוספת `do_PATCH`, העברת `remote_addr = self.client_address[0]`, אכיפת מגבלה קשיחה `MAX_BODY_BYTES` לפני `self.rfile.read(length)` (`347`: `2,048` בתים ב-`/api/v1/analytics/events`, ו-`128 KB` בנתיבים מאומתים), הוספת ניתוב HTML נקי עבור `/admin/analytics`, `/insights`, `/share/<token>`, והרחבת `is_private` (`305-310`) אל `/admin/`, `/share/`, `/api/v1/admin`, `/api/v1/favorites`, `/api/v1/alerts`, `/api/v1/share-links`, ו-`/api/v1/analytics` (כדי להבטיח ש-`main.py:326` לעולם לא יצרף `Access-Control-Allow-Origin: *` ויאכוף `Cache-Control: no-store, private` באופן אחיד). |
| `backend/app/api/v1/endpoints.py` | 23 נקודות קצה REST קיימות (`1430-2315`), `is_private_route` (`1405-1420`), `POST /api/v1/vacations/search` (`2068`), `POST /api/v1/elal-bonus/sync` (`1866`), `GET /api/v1/admin/bonus-sync-status` (`1497`) | הרכבת נתיבי אנליטיקס, אנליטיקס אדמין, מועדפים/קישורי שיתוף, התראות/ביטול רישום ותובנות; פליטת `search_executed` + השדה התוספתי `zero_bonus_alert_suggestion`; הפעלת הערכת התראות אסינכרונית לאחר סנכרון וקיבוץ תמונת-מצב של המלאי; עדכון ברירת מחדל של בדיקת הבריאות מ-`11` ← `18` (`1439`). |
| `backend/app/auth_service.py` | Google OAuth 2.0/PKCE (`1-1102`), `OAUTH_STATE_TTL_SECONDS = 600` (`49`), `DEFAULT_ADMIN_EMAIL_SHA256S` (`51-56`), `sanitize_return_to()` (`132-164`), `require_admin()` (`338-345`), `verify_csrf()` (`500-559`), `handle_callback()` (`905-948`) | פליטת אירוע אנליטיקס `gmail_signin` לאחר יצירת סשן בתוך `handle_callback()`; שימוש חוזר ב-`require_admin()` בכל נתיבי האדמין וב-`sanitize_return_to()` עבור `/?resume_intent=1` ו-`/admin/analytics`. |
| `backend/app/share_email_service.py` | תעבורת `smtplib` בספרייה הסטנדרטית (`81-579`), תבניות HTML דו-לשוניות RTL/LTR, מגביל קצב `10/hr`, תיבת יציאה `SMTP_TEST_MODE=1`, גיבוי Gmail Compose | חילוץ `EmailTransport` לשימוש חוזר; הוספת תבנית סיכום רשימת שמורים מרובת-הצעות ותבנית התראת מושבי בונוס עם כותרות `List-Unsubscribe` לפי RFC 8058. |
| `backend/app/storage_cache/schema.sql` ו-`backend/app/db/schema.sql` | DDL של SQLite בן 11 טבלאות (עותקי מראה זהים של 314 שורות) | צירוף 7 טבלאות תואמות + אינדקסים באופן זהה לשני הקבצים (סה"כ 18 טבלאות). |
| `backend/app/storage_cache/repository.py` | `SQLiteRepository`, `_initialize_database()` (`156-471`), `expected_tables` (`180-192`), `reconcile_live_bonus_slices()` (`1051`, מחיקה מדורגת בשורות `1138-1160`), `get_bonus_sync_diagnostics()` | הרחבת `expected_tables` ו-`expected_indexes`; הוספת מתודות מאגר עבור מלחים יומיים, אירועים, מועדפים, קישורי שיתוף, התראות, משלוחי התראות ותמונות-מצב של מלאי; תיעוד ספירות אזילת מלאי בתוך `reconcile_live_bonus_slices()`. |
| `backend/app/schemas/domain.py` | מוני דומיין (`AirlineSelectionMode`, `DateSelectionMode`, `DIRECT_HOLIDAY_CODES`, `FulfillmentStrategy`, `BONUS_DIRECTION_COVERAGE_VALUES`) | שימוש חוזר בערכי המחרוזות המדויקים של ה-enums באילוצי ה-CHECK של `usage_events`, `saved_proposals` ו-`saved_alerts`. |
| `backend/app/planner_synthesizer/bonus_planner_service.py` | מסנתז החיפוש המרכזי, קישורי יציאה (`375-449`), סינון בונוס במצב `EL_AL_ONLY` (`2847-2853`) | שימוש חוזר בסינון נתיבים/חגים/שבת/יום כיפור ובהרחבת קודי IATA מטרופוליניים מתוך `backend/app/providers/elal_rbd_client.py` (`NYC`, `LON`, `PAR`, `MIL`, `ROM`, `TYO`, `MIA_AREA`, `KIV`) בתוך `AlertMatchingService`. |
| `backend/app/providers/elal_rbd_client.py` | מפענח `rbddataclients` של אל על (מגבלת `2+` מושבים בשורות `112-141`, מפת מטרו `39-48`, תוקף `#live` ל-30 יום בשורה `450`) | שימוש חוזר במפת הרחבת המטרו ובסמנטיקת הטריות של `#live` הן בהערכת ההתראות והן בתמונות-המצב של המחסור. |
| `backend/app/cli/main.py` | כלי ה-CLI `plan-vacation` (`profile`, `calendar`, `bonus-availability`, `search`, `serve`) | הוספת תתי-הפקודות `check-alerts`, `rollup-insights` ו-`prune-salts` להרצה מתוזמנת על ידי `systemd` `.timer`. |
| `frontend/index.html`, `frontend/src/app.js`, `frontend/src/styles/app.css`, `frontend/public/sw.js` | מעטפת Vanilla PWA נטולת בנייה, פס טלמטריית אדמין בכחול כהה, כרטיסי הצעות, `#auth-user-panel` (`#input-notifications-opt-in`), `.awaiting-flights-showcase`, `fvp_pending_oauth_draft`, ו-service worker | הוספת תצוגות `/admin/analytics`, `/insights`, `/share/<token>`, מגירת Dossier Drawer (`♥ שמורים` / `🎯 צייד בונוס`), `.btn-save-favorite`, כרטיס רדאר ל-0 מושבי בונוס, `fvp_pending_oauth_intent_v2` משודרג, חיבורי `sendBeacon` לאנליטיקס ראשון-צד, ועקיפת מטמון ב-`sw.js` v4 עבור `/admin/` ו-`/share/`. |
| `tests/e2e/test_tier1_features.py:3858`, `tests/e2e/test_tier4_scenarios.py:1143,1160`, `tests/test_m1_calendar_and_maximizer.py:146,870`, `tests/test_m3_auth_and_user_isolation.py:878` | חבילות בדיקה קיימות המכילות בדיקות מקודדות-קשיח של `tables_count == 11` | עדכון האימותים מ-`11` ← `18` במהלך מימוש מיגרציית הסכמה M6a (לא לגעת בשלב התכנון). |

#### ‏ב. 11 טבלאות ה-SQLite הקיימות (`backend/app/storage_cache/schema.sql:1-314`)

1. ‏טבלת `users` (`id`, `google_sub`, `email`, `email_verified`, `notification_email`, `notifications_enabled`, `notification_preferences_json`, `notification_consent_updated_at`)
2. ‏טבלת `auth_sessions` (`id`, `user_id`, `token_sha256`, `csrf_token`, `expires_at`, `revoked_at`)
3. ‏טבלת `oauth_login_states` (`state_sha256`, `code_verifier`, `nonce`, `browser_binding_sha256`, `return_to`, `expires_at`)
4. ‏טבלת `family_profiles` (`id`, `user_id`, `is_legacy_quarantined`, ברירות מחדל של משק הבית)
5. ‏טבלת `passenger_loyalty_wallets` (`id`, `family_profile_id`, 10 ערכי `program_code` של תוכניות נאמנות)
6. ‏טבלת `child_frameworks` (`id`, `family_profile_id`, `child_age_years`, `framework_type` הניתן ל-NULL)
7. ‏טבלת `moe_vacation_windows` (`id`, `school_year`, `holiday_code`, `framework_type`, `start_date`, `end_date`, `tlv_airport_closed`)
8. ‏טבלת `flight_search_queries` (`id`, `family_profile_id` הניתן ל-NULL, `date_selection_mode`, `airline_selection_mode`, שדות יעד וסינון)
9. ‏טבלת `elal_bonus_availability` (`id`, `origin_iata`, `destination_iata`, `direction`, `flight_number`, `operating_carrier`, `flight_date`, `economy/premium/business_award_seats`, `*_seats_is_two_plus`, `source_url`, `fetched_at`, `expires_at`)
10. ‏טבלת `flight_itineraries` (`id`, `search_query_id`, `outbound_bonus_id`, `inbound_bonus_id`, `fulfillment_strategy`, `booking_deep_link_url`)
11. ‏טבלת `vacation_option_proposals` (`id`, `search_query_id`, `itinerary_id`, `associated_holiday_codes_json`, `combined_trip_optimization_score`)

#### ‏ג. פער מאומת בפרונטאנד: ברירת המחדל של `airline_selection_mode` (`EL_AL_ONLY`)

‏בעוד שהשרת (`endpoints.py:1020-1023`, `domain.py:123-125`) והגדרות ה-TypeScript הייחוסיות (`frontend/src/types/domain.ts:60`, `frontend/src/components/search/SearchControlPanel.tsx:24-27`) תומכים הן ב-`'EL_AL_ONLY'` והן ב-`'ALL_AIRLINES'`, ממשק הווב הפעיל (`frontend/src/app.js:1069, 6418`) מקודד כיום באופן קשיח `airline_selection_mode: 'EL_AL_ONLY'` ואינו מרנדר מתג לבחירת מצב חברות תעופה. לפיכך:
- ‏העמודה `usage_events.airline_selection_mode` מתעדת את המצב המדויק שאומת בשרת (`'EL_AL_ONLY'` או `'ALL_AIRLINES'`) עבור כל חיפוש מהווב, מה-API ומה-CLI.
- ‏דשבורד האדמין של R2 מרנדר פס יחס אופקי מפולח וקומפקטי (במקום תרשים עוגה בזבזני) המטפל ביחס `100% / 0%` בצורה נקייה עם כיתוב הקשרי מפורש (`"ממשק האתר ממוקד כעת ב-EL AL בלבד; קריאות API/CLI במצב ALL_AIRLINES יוצגו כאן אוטומטית"`), ויאכלס אוטומטית את שני הפלחים אם וכאשר יופעל בעתיד מתג ממשק עבור `ALL_AIRLINES`.

---

## ‏2. תכנון סכמת מסד הנתונים SQLite התואמת (R2, R3, R4)

### ‏2.1 עקרונות תכנון ארכיטקטוניים (Invariants)

1. ‏**טבלת `saved_proposals` בגישת תמונת-מצב תחילה (אפס אובדן נתונים ממחיקות סנכרון מדורגות)**: הפונקציות `SQLiteRepository.reconcile_live_bonus_slices()` (`repository.py:1138-1160`) ו-`seed_initial_data()` (`repository.py:536-563`) מוחקות שורות מ-`vacation_option_proposals` ומ-`flight_itineraries` בכל פעם ששורות `elal_bonus_availability` הבסיסיות אוזלות או מתרעננות. בנוסף, חיפושי אורחים (`persist_results=False`, `endpoints.py:2151`) לעולם אינם כותבים אל `vacation_option_proposals`. לכן, `saved_proposals` מאחסנת תמונת-מצב מלאה ובלתי-ניתנת-לשינוי בפורמט JSON (`proposal_snapshot_json`) בתוספת עמודות מנורמלות-למחצה (denormalized) לשאילתות, ואינה מחזיקה **שום מפתח זר (foreign key) אל `vacation_option_proposals(id)`** (אלא רק הפניה רכה ואופציונלית `source_proposal_id TEXT`).
2. ‏**מחיקת חשבון ושימור אנליטיקס (`ON DELETE SET NULL` מול `ON DELETE CASCADE`)**:
   - ‏נתוני משתמש אישיים (`saved_proposals`, `proposal_share_links`, `saved_alerts`, `alert_deliveries`) משתמשים ב-`REFERENCES users(id) ON DELETE CASCADE` כך ש-`DELETE /api/v1/auth/account` מוחק את כל הרשומות האישיות באופן אטומי.
   - ‏העמודה `usage_events.user_id` משתמשת ב-`REFERENCES users(id) ON DELETE SET NULL` כך שמחיקת חשבון מסירה כל קישור אל ה-`user_id` שנמחק, תוך שימור מדדי מוצר אגרגטיביים אנונימיים (ספירות חיפושים, סיכומי משפך ומגמות של אפס תוצאות).
3. ‏**אסימונים סודיים מגובבים בלבד**: בהתאמה ל-`auth_sessions.token_sha256` (`schema.sql:25`), הן אסימוני שיתוף לבני/בנות זוג (`proposal_share_links.share_token_sha256`) והן אסימוני ביטול רישום להתראות בלחיצה אחת (`saved_alerts.unsubscribe_token_sha256`) לעולם אינם נשמרים בטקסט גלוי ב-SQLite — אלא אך ורק תמציות ה-SHA-256 ההקסדצימליות שלהם.
4. ‏**עמודת `holiday_code` שאינה NULL ב-`bonus_inventory_snapshots`**: מכיוון ש-SQLite מתייחס ל-`NULL != NULL` באילוצי `UNIQUE`, העמודה `bonus_inventory_snapshots.holiday_code` משתמשת ב-`TEXT NOT NULL DEFAULT ''` (`''` עבור דליי היצע חודשיים כלליים, או קודים ספציפיים כגון `'PESACH'`, `'SUKKOT'`) כדי שפעולות upsert מסוג `INSERT ... ON CONFLICT DO UPDATE` יעבדו באופן דטרמיניסטי.
5. ‏**התאמה למוסכמות הקיימות**: מפתח ראשי מסוג UUID v4 `TEXT PRIMARY KEY` לטבלאות ישויות, `INTEGER PRIMARY KEY AUTOINCREMENT` ליומני טלמטריה/תמונות-מצב במודל הוספה-בלבד (append-only), `INTEGER NOT NULL CHECK (col IN (0, 1))` לערכים בוליאניים, ומחרוזות UTC בתקן ISO-8601 הנכתבות באמצעות `_now_iso()` (`YYYY-MM-DDTHH:MM:SSZ`) עם `DEFAULT (datetime('now'))`.

### ‏2.2 הרחבת DDL מלאה וברת-הרצה עבור SQLite (7 טבלאות חדשות + 16 אינדקסים)

‏יש לצרף את ה-DDL הבא באופן זהה לחלוטין הן ל-`backend/app/storage_cache/schema.sql` והן ל-`backend/app/db/schema.sql` (העלאת מניין הטבלאות מ-`11` ← `18`):

```sql
-- [DDL] M6 Schema Extension (Tables 12–18 overall; numbered 9–15 continuing schema.sql's 0a–0c, 1–8 convention; compatible with PRAGMA foreign_keys = ON and SQLite 3.53+)

-- 9. DailyVisitorSalt: Rotating 32-byte CSPRNG daily HMAC keys (auto-purged after 48h; zero raw IP storage)
CREATE TABLE IF NOT EXISTS daily_visitor_salts (
    salt_date TEXT PRIMARY KEY,                    -- UTC date YYYY-MM-DD
    salt_hex TEXT NOT NULL CHECK (length(salt_hex) = 64), -- 32-byte CSPRNG key hex-encoded
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 10. UsageEvent: First-party privacy-preserving server & beacon telemetry ledger
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'page_visit',
        'search_executed',
        'open_proposal',
        'gmail_signin',
        'outbound_booking_click',
        'proposal_saved',
        'proposal_shared',
        'proposal_emailed',
        'alert_created',
        'alert_triggered',
        'insights_viewed'
    )),
    event_date TEXT NOT NULL,                      -- UTC YYYY-MM-DD for fast daily partitioning
    visitor_day_hash TEXT NOT NULL CHECK (length(visitor_day_hash) = 32), -- HMAC-SHA256(daily_salt, ip|ua_family|lang)[:32]
    funnel_session_key TEXT,                       -- Optional daily session correlation hash (same-day only, never persisted in cookies)
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL, -- Scrubbed to NULL on account deletion while keeping anonymous totals
    is_authenticated INTEGER NOT NULL DEFAULT 0 CHECK (is_authenticated IN (0, 1)),
    calendar_mode TEXT CHECK (calendar_mode IS NULL OR calendar_mode IN ('MOE', 'WORKPLACE')),
    date_selection_mode TEXT CHECK (date_selection_mode IS NULL OR date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
    airline_selection_mode TEXT CHECK (airline_selection_mode IS NULL OR airline_selection_mode IN ('EL_AL_ONLY', 'ALL_AIRLINES')),
    holiday_code TEXT,                             -- e.g. 'PESACH', 'SUKKOT', 'BEST_YEAR_MAXIMIZER'
    target_year INTEGER CHECK (target_year IS NULL OR target_year BETWEEN 2025 AND 2035),
    travel_month TEXT,                             -- YYYY-MM derived from departure date or holiday anchor
    destination_iata TEXT,                         -- Primary destination IATA/Metro or 'ANYWHERE'
    destinations_json TEXT,                        -- JSON array of requested destination codes for json_each() breakdown
    seated_passengers_count INTEGER CHECK (seated_passengers_count IS NULL OR seated_passengers_count BETWEEN 1 AND 12),
    results_count INTEGER CHECK (results_count IS NULL OR results_count >= 0),
    bonus_results_count INTEGER CHECK (bonus_results_count IS NULL OR bonus_results_count >= 0),
    is_zero_result INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_result IN (0, 1)),
    is_zero_bonus_seats INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_bonus_seats IN (0, 1)),
    proposal_id TEXT,                              -- Soft reference (never FK; works for ephemeral guest proposals)
    outbound_target TEXT CHECK (outbound_target IS NULL OR outbound_target IN (
        'ELAL_BOOKING',
        'ELAL_RBD_VERIFY',
        'GOOGLE_FLIGHTS'
    )),
    locale TEXT NOT NULL DEFAULT 'he' CHECK (locale IN ('he', 'en')),
    viewport_bucket TEXT CHECK (viewport_bucket IS NULL OR viewport_bucket IN ('mobile', 'tablet', 'desktop')),
    metadata_json TEXT NOT NULL DEFAULT '{}',      -- Non-PII structured attributes (<= 1 KB)
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_usage_events_type_date ON usage_events(event_type, event_date);
CREATE INDEX IF NOT EXISTS idx_usage_events_visitor_date ON usage_events(visitor_day_hash, event_date, event_type, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_events_search_dims ON usage_events(event_date, airline_selection_mode, holiday_code, destination_iata)
    WHERE event_type = 'search_executed';
CREATE INDEX IF NOT EXISTS idx_usage_events_zero_results ON usage_events(event_date, destination_iata, holiday_code, travel_month)
    WHERE event_type = 'search_executed' AND (is_zero_result = 1 OR is_zero_bonus_seats = 1);
CREATE INDEX IF NOT EXISTS idx_usage_events_travel_month ON usage_events(travel_month, destination_iata, holiday_code)
    WHERE event_type = 'search_executed' AND travel_month IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_usage_events_user_id ON usage_events(user_id)
    WHERE user_id IS NOT NULL;

-- 11. SavedProposal: Snapshot-first user shortlist (no cascading FK to vacation_option_proposals)
CREATE TABLE IF NOT EXISTS saved_proposals (
    id TEXT PRIMARY KEY,                           -- UUID v4
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    proposal_fingerprint TEXT NOT NULL,            -- Deterministic SHA-256(dest|dep_date|ret_date|out_flt|in_flt|cabin|strategy)
    source_proposal_id TEXT,                       -- Optional soft reference to originating proposal_id
    origin_iata TEXT NOT NULL DEFAULT 'TLV',
    destination_iata TEXT NOT NULL,
    destination_city_he TEXT NOT NULL,
    destination_city_en TEXT NOT NULL,
    departure_date TEXT NOT NULL,                  -- YYYY-MM-DD
    return_date TEXT NOT NULL,                     -- YYYY-MM-DD
    trip_nights INTEGER NOT NULL CHECK (trip_nights >= 1),
    holiday_code TEXT,                             -- Primary holiday code if applicable
    outbound_flight_number TEXT,                   -- e.g. 'LY385'
    inbound_flight_number TEXT,                    -- e.g. 'LY386'
    primary_cabin TEXT NOT NULL DEFAULT 'ECONOMY' CHECK (primary_cabin IN ('ECONOMY', 'PREMIUM', 'BUSINESS')),
    bonus_direction_coverage TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS' CHECK (bonus_direction_coverage IN (
        'BOTH_DIRECTIONS', 'OUTBOUND_ONLY', 'INBOUND_ONLY', 'NONE'
    )),
    seated_passengers_count INTEGER NOT NULL DEFAULT 2 CHECK (seated_passengers_count BETWEEN 1 AND 12),
    min_points_per_ticket INTEGER NOT NULL DEFAULT 0 CHECK (min_points_per_ticket >= 0),
    total_matmid_points INTEGER NOT NULL DEFAULT 0 CHECK (total_matmid_points >= 0),
    workdays_off_required REAL,                    -- Saved workday cost for comparison matrix
    combined_trip_optimization_score REAL NOT NULL DEFAULT 0.0 CHECK (combined_trip_optimization_score BETWEEN 0.0 AND 100.0),
    user_note TEXT NOT NULL DEFAULT '' CHECK (length(user_note) <= 300), -- Short luggage-tag comparison note
    proposal_snapshot_json TEXT NOT NULL,          -- Full immutable serialized proposal & itinerary JSON
    live_availability_status TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (live_availability_status IN (
        'AVAILABLE', 'LOW_SEATS', 'SOLD_OUT', 'DATE_PASSED', 'UNKNOWN'
    )),
    live_outbound_seats INTEGER CHECK (live_outbound_seats IS NULL OR live_outbound_seats BETWEEN 0 AND 9),
    live_inbound_seats INTEGER CHECK (live_inbound_seats IS NULL OR live_inbound_seats BETWEEN 0 AND 9),
    last_rechecked_at TEXT,
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, proposal_fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_saved_proposals_user_active ON saved_proposals(user_id, is_archived, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_saved_proposals_dest_dates ON saved_proposals(destination_iata, departure_date, return_date);

-- 12. ProposalShareLink: Revocable, expiring, zero-PII partner share links (SHA-256 token hash only)
CREATE TABLE IF NOT EXISTS proposal_share_links (
    id TEXT PRIMARY KEY,                           -- UUID v4
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    share_token_sha256 TEXT NOT NULL UNIQUE CHECK (length(share_token_sha256) = 64),
    title TEXT NOT NULL DEFAULT '',                -- Optional title e.g. 'אופציות לפסח 2027'
    personal_note TEXT NOT NULL DEFAULT '' CHECK (length(personal_note) <= 300),
    saved_proposal_ids_json TEXT NOT NULL,         -- JSON array of 1..5 saved_proposals.id
    snapshot_payload_json TEXT NOT NULL,           -- Frozen zero-PII array of shortlisted cards + notes for partner view
    locale TEXT NOT NULL DEFAULT 'he' CHECK (locale IN ('he', 'en')),
    view_count INTEGER NOT NULL DEFAULT 0 CHECK (view_count >= 0),
    last_viewed_at TEXT,
    expires_at TEXT NOT NULL,                      -- Default now + 30 days
    revoked_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_share_links_user ON proposal_share_links(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_share_links_expires ON proposal_share_links(expires_at);

-- 13. SavedAlert: Account-linked El Al bonus-seat watchlists ("צייד כרטיסי בונוס")
CREATE TABLE IF NOT EXISTS saved_alerts (
    id TEXT PRIMARY KEY,                           -- UUID v4
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    alert_name TEXT NOT NULL DEFAULT '' CHECK (length(alert_name) <= 120),
    origin_iata TEXT NOT NULL DEFAULT 'TLV',
    destination_iatas_json TEXT NOT NULL CHECK (json_valid(destination_iatas_json)),          -- User-selected 1..5 airport/metro codes e.g. '["ROM","ATH"]'
    expanded_airport_iatas_json TEXT NOT NULL CHECK (json_valid(expanded_airport_iatas_json)), -- Normalized 3-letter airport IATAs via elal_rbd_client.METRO_IATA_EXPANSION e.g. '["FCO","ATH"]'
    date_selection_mode TEXT NOT NULL CHECK (date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
    holiday_code TEXT,                             -- e.g. 'PESACH', 'SUKKOT'
    target_year INTEGER CHECK (target_year IS NULL OR target_year BETWEEN 2025 AND 2035),
    window_start_date TEXT NOT NULL,               -- Resolved ISO YYYY-MM-DD earliest outbound
    window_end_date TEXT NOT NULL,                 -- Resolved ISO YYYY-MM-DD latest inbound
    min_trip_nights INTEGER NOT NULL DEFAULT 4 CHECK (min_trip_nights >= 1),
    max_trip_nights INTEGER NOT NULL DEFAULT 10 CHECK (max_trip_nights >= min_trip_nights),
    required_seats INTEGER NOT NULL DEFAULT 2 CHECK (required_seats BETWEEN 1 AND 8),
    match_direction TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS' CHECK (match_direction IN (
        'BOTH_DIRECTIONS', 'ANY_DIRECTION', 'OUTBOUND_ONLY'
    )),
    preferred_cabins_json TEXT NOT NULL DEFAULT '["ECONOMY"]', -- Subset of ECONOMY/PREMIUM/BUSINESS
    allow_split_cabin INTEGER NOT NULL DEFAULT 1 CHECK (allow_split_cabin IN (0, 1)),
    include_sundor_flights INTEGER NOT NULL DEFAULT 1 CHECK (include_sundor_flights IN (0, 1)),
    avoid_shabbat_and_yom_kippur INTEGER NOT NULL DEFAULT 0 CHECK (avoid_shabbat_and_yom_kippur IN (0, 1)),
    max_points_per_ticket INTEGER CHECK (max_points_per_ticket IS NULL OR max_points_per_ticket > 0),
    created_from_zero_bonus INTEGER NOT NULL DEFAULT 0 CHECK (created_from_zero_bonus IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PAUSED', 'TRIGGERED', 'EXPIRED')),
    cooldown_hours INTEGER NOT NULL DEFAULT 24 CHECK (cooldown_hours BETWEEN 1 AND 168),
    last_checked_at TEXT,
    last_matched_fingerprint TEXT,
    last_notified_at TEXT,
    notification_count INTEGER NOT NULL DEFAULT 0 CHECK (notification_count >= 0),
    unsubscribe_token_sha256 TEXT NOT NULL UNIQUE CHECK (length(unsubscribe_token_sha256) = 64),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_saved_alerts_user_status ON saved_alerts(user_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_saved_alerts_active_window ON saved_alerts(status, window_start_date, window_end_date)
    WHERE status = 'ACTIVE';

-- 14. AlertDelivery: Audit log & transient retry tracking for bonus-seat alert emails
CREATE TABLE IF NOT EXISTS alert_deliveries (
    id TEXT PRIMARY KEY,                           -- UUID v4
    alert_id TEXT NOT NULL REFERENCES saved_alerts(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    match_fingerprint TEXT NOT NULL,               -- SHA-256 of matched flight IDs + seat tiers
    matched_flights_json TEXT NOT NULL,            -- JSON summary of matched outbound/inbound flights & seat flags
    delivery_status TEXT NOT NULL CHECK (delivery_status IN (
        'SENT', 'SKIPPED_OPT_OUT', 'SKIPPED_COOLDOWN', 'FAILED_SMTP', 'TEST_OUTBOX'
    )),
    retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count BETWEEN 0 AND 3),
    error_code TEXT,                               -- Redacted non-PII error code if FAILED_SMTP
    sent_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_alert_deliveries_alert_time ON alert_deliveries(alert_id, sent_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_deliveries_retry ON alert_deliveries(delivery_status, retry_count, sent_at)
    WHERE delivery_status = 'FAILED_SMTP';

-- 15. BonusInventorySnapshot: Daily & post-sync scarcity and depletion velocity ledger
CREATE TABLE IF NOT EXISTS bonus_inventory_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_date TEXT NOT NULL,                   -- UTC YYYY-MM-DD
    destination_iata TEXT NOT NULL,                -- Exact 3-letter airport IATA (e.g. 'FCO', 'ATH', 'BKK')
    travel_month TEXT NOT NULL,                    -- YYYY-MM
    holiday_code TEXT NOT NULL DEFAULT '',         -- '' for general monthly bucket, or MoE/workplace holiday_code
    active_flights_count INTEGER NOT NULL DEFAULT 0 CHECK (active_flights_count >= 0),
    two_plus_seat_flights_count INTEGER NOT NULL DEFAULT 0 CHECK (two_plus_seat_flights_count >= 0),
    economy_seat_flights_count INTEGER NOT NULL DEFAULT 0 CHECK (economy_seat_flights_count >= 0),
    premium_seat_flights_count INTEGER NOT NULL DEFAULT 0 CHECK (premium_seat_flights_count >= 0),
    business_seat_flights_count INTEGER NOT NULL DEFAULT 0 CHECK (business_seat_flights_count >= 0),
    sold_out_events_count INTEGER NOT NULL DEFAULT 0 CHECK (sold_out_events_count >= 0), -- Incremented in reconcile_live_bonus_slices
    avg_min_points INTEGER CHECK (avg_min_points IS NULL OR avg_min_points >= 0),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(snapshot_date, destination_iata, travel_month, holiday_code)
);
CREATE INDEX IF NOT EXISTS idx_inventory_snap_month_dest ON bonus_inventory_snapshots(travel_month, destination_iata, snapshot_date DESC);
CREATE INDEX IF NOT EXISTS idx_inventory_snap_date ON bonus_inventory_snapshots(snapshot_date DESC, destination_iata);
```

### ‏2.3 תוכנית מיגרציה וסנכרון בדיקות

‏בעת מימוש שלב M6a:
1. ‏יש לשמור על הקבצים `backend/app/storage_cache/schema.sql` ו-`backend/app/db/schema.sql` **זהים בית-מול-בית** (לוודא באמצעות `diff -u`).
2. ‏בתוך `SQLiteRepository._initialize_database()` (`backend/app/storage_cache/repository.py:180-210`), יש להוסיף את 7 שמות הטבלאות החדשות אל `expected_tables` (`11` ← `18`) ואת 16 שמות האינדקסים החדשים אל `expected_indexes`. מאחר שכל הפקודות משתמשות ב-`CREATE TABLE IF NOT EXISTS` וב-`CREATE INDEX IF NOT EXISTS`, השדרוג במקום של `/opt/family_vacation_planner/data/vacation_planner.db` הוא **אידמפוטנטי ב-100% וללא זמן השבתה (zero-downtime)**.
3. ‏יש לעדכן את ערך ברירת המחדל הגיבויי ב-`endpoints.py:1439` (`tables_count`: `11` ← `18`) ואת בדיקות ה-`tables_count == 11` המקודדות קשיח בקבצים הבאים:
   - ‏קובץ `tests/e2e/test_tier1_features.py:3858`
   - ‏קובץ `tests/e2e/test_tier4_scenarios.py:1143, 1160`
   - ‏קובץ `tests/test_m1_calendar_and_maximizer.py:146, 870`
   - ‏קובץ `tests/test_m3_auth_and_user_isolation.py:878`

---

## ‏3. אנליטיקס ראשון-צד בצד השרת ודשבורד אדמין פרטי (R2)

### ‏3.1 ארכיטקטורת פרטיות ללא באנר עוגיות וללא שמירת IP גולמי

‏ארכיטקטורת האנליטיקס משיגה נראות מוצרית מלאה מבלי להפעיל חובת באנר הסכמה לעוגיות תחת דירקטיבת ה-ePrivacy / GDPR האירופית או חוק הגנת הפרטיות הישראלי:

| מנגנון הגנת פרטיות | מנגנון קונקרטי | אינווריאנט אימות |
|---|---|---|
| **אפס סקריפטים חיצוניים** | אחסון SQLite מראשון-צד ב-100%; ללא Google Analytics, Plausible, PostHog, Meta Pixel או סקריפטים מ-CDN. | לשונית הרשת / מדיניות CSP מציגות אפס בקשות טלמטריה לדומיינים חיצוניים. |
| **אפס עוגיות אנליטיקס** | אין עוגיית מזהה מבקר ואין מזהה מעקב ב-`localStorage`. העוגייה היחידה שמוגדרת אי פעם היא `__Host-fvp_session` (`HttpOnly; Secure; SameSite=Lax`), שהיא הכרחית בלבד ומונפקת רק לאחר התחברות מפורשת עם Gmail. | אורחים גולשים כשנכתבות אפס עוגיות. |
| **אפס אחסון של כתובת IP גולמית** | הערך `remote_addr` (`self.client_address[0]`) מועבר בזיכרון אל `router.dispatch()`. כאשר `remote_addr in ("127.0.0.1", "::1")` (פרוקסי הפוך מקומי ואמין של Caddy על `family-vacation-planner-vm`), השרת מחלץ את כתובת ה-IP השמאלית ביותר מ-`X-Forwarded-For`; אחרת הוא משתמש ישירות ב-`remote_addr` (וכך מונע זיוף `X-Forwarded-For` בחיבורים ישירים). | כתובת ה-IP הגולמית קיימת אך ורק כמשתנה מקומי זמני במהלך חישוב ה-HMAC — ואינה נכתבת לעולם ל-SQLite, ל-`metadata_json`, לעקבות שגיאה (error traces) או לתגובות HTTP. |
| **מלח CSPRNG המתחלף יומית** | הפונקציה `AnalyticsService.get_or_create_daily_salt(utc_date)` מייצרת מפתח של 32 בתים באמצעות `secrets.token_hex(32)` לכל יום UTC בטבלה `daily_visitor_salts` ומוחקת כל שורה שבה `salt_date < date('now', '-2 days')`. | הצלבת מבקרים בין ימים הופכת לבלתי-אפשרית קריפטוגרפית ברגע שפג תוקף המלח לאחר 48 שעות. |
| **גיבוב מבקר אנונימי יומי** | חישוב `visitor_day_hash = hmac.new(bytes.fromhex(salt_hex), f"{client_ip}\|{ua_family}\|{primary_lang}".encode("utf-8"), hashlib.sha256).hexdigest()[:32]` שבו `ua_family` מקובץ לאחת מ-6 קטגוריות גסות (`chrome`, `safari`, `firefox`, `edge`, `mobile_app`, `other`) והשדה `primary_lang` הוא `he` / `en` / `other`. | דיוק גבוה לייחוס משפך (funnel attribution) באותו יום; אנונימיזציה בלתי הפיכה בין ימים. |
| **סינון בוטים וזחלנים** | בקשות שתואמות חתימות User-Agent נפוצות של זחלנים (`bot`, `crawler`, `spider`, `headless`, `curl/`, `python-urllib`, `uptime`, `healthcheck`, `googlebot`, `bingbot`) מוחרגות מרישום `page_visit`. | מכני המשפך משקפים ביקורים אנושיים אמיתיים. |

### ‏3.2 טקסונומיית אירועים היברידית ונקודות מגע מדויקות בקוד

‏שילוב של **ווים סמכותיים בצד השרת (server-authoritative hooks)** (חסינים לחוסמי פרסומות) עם **Beacon מראשון-צד המוגבל לרשימת היתר קשיחה** לוכד במדויק כל שלב במשפך:

| סוג אירוע | שכבה | נקודת מגע קיימת מדויקת | דה-דופליקציה ומעקות בטיחות | ממדים מרכזיים שנשמרים |
|---|---|---|---|---|
| `page_visit` | **צד שרת** (`GET /`, `GET /insights`, `GET /share/<token>`) + גיבוי מטמון לא-מקוון של PWA דרך Beacon (`source="sw_cache"`) | הקובץ `backend/app/main.py:358-365` (`do_GET`) + הקובץ `frontend/src/app.js:6225` (`loadInitialData`) | דילוג על חתימות UA של בוטים; התעלמות מ-`/api/*`, מ-`/admin/*` ומקבצים סטטיים `.css`/`.js`/`.jpg`; דה-דופליקציה של ביקורים ייחודיים יומיים לפי `DISTINCT visitor_day_hash` | `event_date`, `visitor_day_hash`, `is_authenticated`, `locale`, `viewport_bucket` |
| `search_executed` | **צד שרת** (סמכותי) | הקובץ `backend/app/api/v1/endpoints.py:2148-2210` (`POST /api/v1/vacations/search`) | נרשם פעם אחת לכל ביצוע חיפוש תקין עם HTTP 200 (גם עבור אורח עם `inline_profile` וגם עבור משתמש מחובר) | `is_authenticated`, `calendar_mode`, `date_selection_mode`, `airline_selection_mode`, `holiday_code`, `target_year`, `travel_month`, `destination_iata`, `destinations_json`, `seated_passengers_count`, `results_count`, `bonus_results_count`, `is_zero_result`, `is_zero_bonus_seats` |
| `open_proposal` | **Beacon לקוח** (`POST /api/v1/analytics/events`) | הקובץ `frontend/src/app.js:3904` (`openBookingHandoffModal`), הקובץ `app.js:4364` (`openSharePlanModal`), הרחבת KPI/טיסה בכרטיס, ולחיצה על `btn-save-favorite` | הלקוח מבצע דה-דופליקציה של פעם אחת לכל `(proposal_id, trigger_type)` בסשן דף; השרת מאמת מול רשימת ההיתר | `proposal_id`, `destination_iata`, `travel_month`, `holiday_code`, `metadata_json.trigger` (`booking_guide\|share\|favorite\|expand`) |
| `gmail_signin` | **צד שרת** (סמכותי) | הקובץ `backend/app/auth_service.py:935` (`handle_callback` מיד לאחר הוספת הרשומה ל-`auth_sessions`) | נרשם פעם אחת לכל התחברות OAuth שהושלמה | `user_id`, `is_authenticated=1`, `metadata_json.is_new_user`, `metadata_json.return_to` |
| `outbound_booking_click` | **Beacon לקוח** (`navigator.sendBeacon` / `fetch(..., {keepalive: true})`) | הקובץ `frontend/src/app.js:7257-7280` (לחיצה ישירה על `a.btn-elal-book`) וגם `app.js:7052-7062` (`a[data-handoff-cta]` בתוך `#booking-handoff-cta-group`) | נורה באופן סינכרוני בעת הלחיצה לפני שהלשונית החיצונית נפתחת | `proposal_id`, `destination_iata`, `travel_month`, `holiday_code`, `outbound_target` (`ELAL_BOOKING\|ELAL_RBD_VERIFY\|GOOGLE_FLIGHTS`), `metadata_json.cta_variant` |
| `proposal_saved` | **צד שרת** | נקודת קצה חדשה `POST /api/v1/favorites` | נרשם ביצירת מועדף חדש בלבד (לא בעדכון כפול / upsert) | `user_id`, `destination_iata`, `travel_month`, `holiday_code` |
| `proposal_shared` / `proposal_emailed` | **צד שרת** | נקודות קצה חדשות `POST /api/v1/favorites/share-link`, `POST /api/v1/favorites/email-summary`, ונקודת הקצה הקיימת `POST /api/v1/share/email` (`endpoints.py:1481`) | נרשם בעת הצלחה עם HTTP 200 | `user_id`, `metadata_json.channel` (`link\|email`), `metadata_json.items_count` |
| `alert_created` / `alert_triggered` | **צד שרת** | נקודת קצה חדשה `POST /api/v1/alerts` וכן `AlertEvaluatorWorker` | נרשם בעת יצירת התראה / מסירה מוצלחת של אימייל | `user_id`, `destination_iata`, `holiday_code`, `metadata_json.created_from_zero_bonus` |
| `insights_viewed` | **Beacon לקוח** | טעינת תצוגת `/insights` החדשה ולחיצה על מיקרו-אות (micro-signal) מוטמע | פעם אחת לכל טעינת תצוגה | `destination_iata`, `holiday_code`, `metadata_json.entry` (`nav\|micro_signal`) |

#### ‏חוזה ה-Beacon מראשון-צד: `POST /api/v1/analytics/events`

- ‏**אימות (Auth)**: סשן אופציונלי (גם אורחים וגם משתמשים מחוברים מורשים; אין צורך ב-CSRF מכיוון שהנקודה כותבת אך ורק טלמטריה נטולת PII מרשימת ההיתר ולעולם אינה משנה מצב משתמש, ועדיין בודקת מקור זהה ב-`Origin`/`Referer` כאשר הם קיימים).
- ‏**רשימת היתר קשיחה לאירועי לקוח**: מקבלת **אך ורק** את `open_proposal`, `outbound_booking_click`, `insights_viewed`, וכן `page_visit` **אך ורק כאשר `metadata.source == "sw_cache"`** (גיבוי מעטפת PWA לא-מקוונת). כל ניסיון לשלוח אירועים סמכותיים של צד שרת (`search_executed`, `gmail_signin`, `proposal_saved`, `proposal_shared`, `proposal_emailed`, `alert_created`, `alert_triggered`) או ערכי `event_type` לא מוכרים נדחה עם `400 Bad Request`.
- ‏**תעבורת לקוח**: ה-Frontend משדר Beacons באמצעות `navigator.sendBeacon('/api/v1/analytics/events', new Blob([JSON.stringify(payload)], { type: 'application/json' }))` (עם גיבוי אל `fetch('/api/v1/analytics/events', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(payload), keepalive: true })`).
- ‏**הגבלת קצב (Rate Limit)**: חלון גולש בזיכרון של `60` אירועים לדקה לכל `visitor_day_hash` (מחזיר `429` שנדחה בשקט בצד הלקוח).
- ‏**מגן גודל גוף קשיח (`backend/app/main.py:347`)**: מכיוון ש-`_read_json_body()` קוראת כיום ל-`self.rfile.read(length)` ללא חסם עליון, שלב M6a חייב לאכוף בדיקת `MAX_BODY_BYTES` קשיחה **לפני** הקריאה מ-`self.rfile` (`2,048` בתים ב-`/api/v1/analytics/events`, ו-`128 KB` בנתיבים מאומתים, תוך החזרת `413 Payload Too Large` במקרה חריגה). בנוסף, המטפל מסיר/דוחה כל מפתח שדומה ל-PII (`email`, `name`, `phone`, `ip`, `cookie`, `token`).
- ‏**תגובה**: `204 No Content` עם `Cache-Control: no-store, private` (מכוסה על ידי `is_private` המורחב ב-`main.py:305-310`, וללא שום כותרת `Access-Control-Allow-Origin: *`).

```json
// Request: POST /api/v1/analytics/events
{
  "event_type": "outbound_booking_click",
  "proposal_id": "prop-fco-2027-04-14",
  "destination_iata": "ROM",
  "holiday_code": "PESACH",
  "travel_month": "2027-04",
  "outbound_target": "ELAL_BOOKING",
  "locale": "he",
  "viewport_bucket": "desktop",
  "metadata": {
    "cta_variant": "full_party",
    "bonus_coverage": "BOTH_DIRECTIONS"
  }
}
```

### ‏3.3 שאילתות אנליטיקס קונקרטיות ומאומתות ב-SQLite

‏כל השאילתות שלהלן רצות ישירות מול SQLite בגרסה `3.54.1` כאשר `:start_date` ו-`:end_date` (בפורמט `YYYY-MM-DD`) קשורים בבטחה באמצעות SQL מפורמטר:

#### ‏מדד 1 — חיפושים יומיים: אורחים לעומת משתמשים מחוברים

```sql
-- [QUERY: analytics_daily_searches]
SELECT
    event_date,
    COUNT(*) AS total_searches,
    SUM(CASE WHEN is_authenticated = 0 THEN 1 ELSE 0 END) AS guest_searches,
    SUM(CASE WHEN is_authenticated = 1 THEN 1 ELSE 0 END) AS signed_in_searches,
    COUNT(DISTINCT visitor_day_hash) AS unique_searchers,
    SUM(is_zero_result) AS zero_result_searches,
    SUM(is_zero_bonus_seats) AS zero_bonus_searches
FROM usage_events
WHERE event_type = 'search_executed'
  AND event_date BETWEEN :start_date AND :end_date
GROUP BY event_date
ORDER BY event_date ASC;
```

#### ‏מדד 2a — החגים הפופולריים ביותר

```sql
-- [QUERY: analytics_popular_holidays]
WITH normalized AS (
    SELECT
        COALESCE(NULLIF(UPPER(TRIM(holiday_code)), ''), 'SPECIFIC_DATES') AS holiday_bucket,
        COALESCE(NULLIF(TRIM(date_selection_mode), ''), 'SPECIFIC_DATES') AS date_selection_mode,
        visitor_day_hash,
        is_zero_bonus_seats
    FROM usage_events
    WHERE event_type = 'search_executed'
      AND event_date BETWEEN :start_date AND :end_date
)
SELECT
    holiday_bucket,
    date_selection_mode,
    COUNT(*) AS search_count,
    COUNT(DISTINCT visitor_day_hash) AS unique_visitors,
    ROUND(100.0 * SUM(is_zero_bonus_seats) / NULLIF(COUNT(*), 0), 1) AS zero_bonus_rate_pct
FROM normalized
GROUP BY 1, 2
ORDER BY search_count DESC
LIMIT 12;
```

#### ‏מדד 2b — היעדים הפופולריים ביותר (פירוק ריבוי יעדים ב-`json_each` + נתח נפרד עבור `'ANYWHERE'`)

```sql
-- [QUERY: analytics_popular_destinations]
WITH expanded_dests AS (
    SELECT DISTINCT
        ue.id AS event_id,
        ue.visitor_day_hash,
        ue.is_zero_bonus_seats,
        COALESCE(NULLIF(UPPER(TRIM(CAST(je.value AS TEXT))), ''), 'ANYWHERE') AS dest_code
    FROM usage_events ue,
         json_each(
             CASE
                 WHEN ue.destinations_json IS NOT NULL
                  AND json_valid(ue.destinations_json)
                  AND json_type(ue.destinations_json) = 'array'
                  AND json_array_length(ue.destinations_json) > 0
                 THEN ue.destinations_json
                 WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
                 THEN json_array(UPPER(TRIM(ue.destination_iata)))
                 ELSE '["ANYWHERE"]'
             END
         ) je
    WHERE ue.event_type = 'search_executed'
      AND ue.event_date BETWEEN :start_date AND :end_date
),
totals AS (
    SELECT COUNT(*) AS total_searches
    FROM usage_events
    WHERE event_type = 'search_executed'
      AND event_date BETWEEN :start_date AND :end_date
)
SELECT
    ed.dest_code AS destination_iata,
    CASE WHEN ed.dest_code = 'ANYWHERE' THEN 1 ELSE 0 END AS is_anywhere_bucket,
    COUNT(DISTINCT ed.event_id) AS search_count,
    COUNT(DISTINCT ed.visitor_day_hash) AS unique_visitors,
    ROUND(100.0 * COUNT(DISTINCT ed.event_id) / NULLIF((SELECT total_searches FROM totals), 0), 1) AS share_of_searches_pct,
    ROUND(100.0 * SUM(ed.is_zero_bonus_seats) / NULLIF(COUNT(*), 0), 1) AS zero_bonus_rate_pct
FROM expanded_dests ed
GROUP BY ed.dest_code
ORDER BY is_anywhere_bucket ASC, search_count DESC
LIMIT 15;
```

#### ‏מדד 3 — יחס מצבי `EL_AL_ONLY` לעומת `ALL_AIRLINES`

```sql
-- [QUERY: analytics_airline_mode_ratio]
WITH mode_counts AS (
    SELECT
        COALESCE(airline_selection_mode, 'EL_AL_ONLY') AS airline_selection_mode,
        COUNT(*) AS search_count,
        SUM(CASE WHEN is_authenticated = 1 THEN 1 ELSE 0 END) AS signed_in_count,
        SUM(CASE WHEN is_authenticated = 0 THEN 1 ELSE 0 END) AS guest_count
    FROM usage_events
    WHERE event_type = 'search_executed'
      AND event_date BETWEEN :start_date AND :end_date
    GROUP BY COALESCE(airline_selection_mode, 'EL_AL_ONLY')
),
grand_total AS (
    SELECT COALESCE(SUM(search_count), 0) AS total_searches FROM mode_counts
)
SELECT
    mc.airline_selection_mode,
    mc.search_count,
    mc.guest_count,
    mc.signed_in_count,
    ROUND(100.0 * mc.search_count / NULLIF(gt.total_searches, 0), 1) AS share_pct
FROM mode_counts mc
CROSS JOIN grand_total gt
ORDER BY mc.search_count DESC;
```

#### ‏מדד 4 — חיפושים עם אפס תוצאות ואפס מושבי בונוס (מדורגים לתעדוף סנכרון)

```sql
-- [QUERY: analytics_zero_result_searches]
WITH normalized_zero AS (
    SELECT DISTINCT
        ue.id AS event_id,
        COALESCE(NULLIF(UPPER(TRIM(CAST(je.value AS TEXT))), ''), 'ANYWHERE') AS destination_iata,
        COALESCE(NULLIF(UPPER(TRIM(ue.holiday_code)), ''), 'SPECIFIC_DATES') AS holiday_code,
        COALESCE(NULLIF(TRIM(ue.travel_month), ''), 'UNSPECIFIED') AS travel_month,
        COALESCE(NULLIF(UPPER(TRIM(ue.calendar_mode)), ''), 'WORKPLACE') AS calendar_mode,
        COALESCE(ue.seated_passengers_count, 2) AS seated_passengers_count,
        ue.is_zero_result,
        ue.is_zero_bonus_seats,
        ue.visitor_day_hash,
        ue.created_at
    FROM usage_events ue,
         json_each(
             CASE
                 WHEN ue.destinations_json IS NOT NULL
                  AND json_valid(ue.destinations_json)
                  AND json_type(ue.destinations_json) = 'array'
                  AND json_array_length(ue.destinations_json) > 0
                 THEN ue.destinations_json
                 WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
                 THEN json_array(UPPER(TRIM(ue.destination_iata)))
                 ELSE '["ANYWHERE"]'
             END
         ) je
    WHERE ue.event_type = 'search_executed'
      AND ue.event_date BETWEEN :start_date AND :end_date
      AND (ue.is_zero_result = 1 OR ue.is_zero_bonus_seats = 1)
)
SELECT
    destination_iata,
    holiday_code,
    travel_month,
    calendar_mode,
    ROUND(AVG(seated_passengers_count), 1) AS avg_seated_pax,
    COUNT(DISTINCT event_id) AS zero_searches_count,
    SUM(is_zero_result) AS strict_zero_results_count,
    SUM(is_zero_bonus_seats) AS zero_bonus_seats_count,
    COUNT(DISTINCT visitor_day_hash) AS affected_visitors,
    MAX(created_at) AS last_seen_at
FROM normalized_zero
GROUP BY 1, 2, 3, 4
ORDER BY zero_searches_count DESC, last_seen_at DESC
LIMIT 25;
```

#### ‏מדד 5 — משפך המרה בן 5 שלבים (`page_visit` → `search_executed` → `open_proposal` → `gmail_signin` → `outbound_booking_click`)

‏מחשב **גם** התקדמות שלבים כרונולוגית קשיחה באותו יום (תוך שימוש ב-CTEs משורשרים ברצף, כך שמבקר שלוחץ על קישור יוצא כאורח, לאחר מכן מתחבר, ולאחר מכן לוחץ שוב על קישור יוצא לאחר ההתחברות עדיין נספר כהמרה סדורה בשלב 5, בעוד שלחיצה שלא בסדר ללא לחיצה מאוחרת יותר לאחר ההתחברות נשארת מוחרגת) **וגם** ספירות מבקרים יומיות גולמיות ולא-סדורות לשקיפות אבחונית מלאה:

```sql
-- [QUERY: analytics_conversion_funnel]
WITH funnel_events AS (
    SELECT event_date, visitor_day_hash, event_type, created_at
    FROM usage_events
    WHERE event_date BETWEEN :start_date AND :end_date
      AND event_type IN (
          'page_visit',
          'search_executed',
          'open_proposal',
          'gmail_signin',
          'outbound_booking_click'
      )
),
raw_steps AS (
    SELECT
        event_date,
        visitor_day_hash,
        MAX(CASE WHEN event_type = 'page_visit' THEN 1 ELSE 0 END) AS s1_raw,
        MAX(CASE WHEN event_type = 'search_executed' THEN 1 ELSE 0 END) AS s2_raw,
        MAX(CASE WHEN event_type = 'open_proposal' THEN 1 ELSE 0 END) AS s3_raw,
        MAX(CASE WHEN event_type = 'gmail_signin' THEN 1 ELSE 0 END) AS s4_raw,
        MAX(CASE WHEN event_type = 'outbound_booking_click' THEN 1 ELSE 0 END) AS s5_raw
    FROM funnel_events
    GROUP BY event_date, visitor_day_hash
),
s1 AS (
    SELECT event_date, visitor_day_hash, MIN(created_at) AS t_visit
    FROM funnel_events
    WHERE event_type = 'page_visit'
    GROUP BY event_date, visitor_day_hash
),
s2 AS (
    SELECT s1.event_date, s1.visitor_day_hash, MIN(e.created_at) AS t_search
    FROM s1
    JOIN funnel_events e
      ON e.event_date = s1.event_date
     AND e.visitor_day_hash = s1.visitor_day_hash
     AND e.event_type = 'search_executed'
     AND e.created_at >= s1.t_visit
    GROUP BY s1.event_date, s1.visitor_day_hash
),
s3 AS (
    SELECT s2.event_date, s2.visitor_day_hash, MIN(e.created_at) AS t_open
    FROM s2
    JOIN funnel_events e
      ON e.event_date = s2.event_date
     AND e.visitor_day_hash = s2.visitor_day_hash
     AND e.event_type = 'open_proposal'
     AND e.created_at >= s2.t_search
    GROUP BY s2.event_date, s2.visitor_day_hash
),
s4 AS (
    SELECT s3.event_date, s3.visitor_day_hash, MIN(e.created_at) AS t_signin
    FROM s3
    JOIN funnel_events e
      ON e.event_date = s3.event_date
     AND e.visitor_day_hash = s3.visitor_day_hash
     AND e.event_type = 'gmail_signin'
     AND e.created_at >= s3.t_open
    GROUP BY s3.event_date, s3.visitor_day_hash
),
s5 AS (
    SELECT s4.event_date, s4.visitor_day_hash, MIN(e.created_at) AS t_outbound
    FROM s4
    JOIN funnel_events e
      ON e.event_date = s4.event_date
     AND e.visitor_day_hash = s4.visitor_day_hash
     AND e.event_type = 'outbound_booking_click'
     AND e.created_at >= s4.t_signin
    GROUP BY s4.event_date, s4.visitor_day_hash
)
SELECT
    (SELECT COUNT(*) FROM s1) AS step1_visit_ordered,
    (SELECT COUNT(*) FROM s2) AS step2_search_ordered,
    (SELECT COUNT(*) FROM s3) AS step3_open_proposal_ordered,
    (SELECT COUNT(*) FROM s4) AS step4_gmail_signin_ordered,
    (SELECT COUNT(*) FROM s5) AS step5_outbound_click_ordered,
    COALESCE(SUM(s1_raw), 0) AS step1_visit_raw,
    COALESCE(SUM(s2_raw), 0) AS step2_search_raw,
    COALESCE(SUM(s3_raw), 0) AS step3_open_proposal_raw,
    COALESCE(SUM(s4_raw), 0) AS step4_gmail_signin_raw,
    COALESCE(SUM(s5_raw), 0) AS step5_outbound_click_raw
FROM raw_steps;
```

‏*(הערה: משתמשים חוזרים שכבר מחוברים עשויים לעבור ישירות מ-`open_proposal` אל `outbound_booking_click` מבלי לחזור על `gmail_signin` באותו יום; הצגת המשפך הסדור הקשיח בן 5 השלבים לצד הספירות הגולמיות לכל שלב מונעת פירוש שגוי של לחיצות משתמשים חוזרים ונאמנים כנשירה.)*

### ‏3.4 הרשאת אדמין לבעלים בלבד וחוזי API

#### ‏מטריצת אכיפת הרשאות ומטמון

| בקשה | מצב הפונה | תגובת השרת | כותרות חובה |
|---|---|---|---|
| `GET /admin/analytics` | אורח לא מאומת | הפניה `302 Found` → `/api/v1/auth/google/login?return_to=/admin/analytics` | `Cache-Control: no-store, private`, `Vary: Cookie` |
| `GET /admin/analytics` | חשבון Gmail מאומת שאינו הבעלים (`is_admin == False`) | שגיאת `403 Forbidden` (דף HTML סטטי מינימלי של גישה נדחית; אפס תוויות מדדים או סכימה מרונדרות) | `Cache-Control: no-store, private`, `Vary: Cookie` |
| `GET /admin/analytics` | חשבון Gmail מאומת של הבעלים (`require_admin()` עובר) | תגובת `200 OK` (מגיש את מעטפת האפליקציה בתצוגת אנליטיקס אדמין) | `Cache-Control: no-store, private`, `Vary: Cookie` |
| `GET /api/v1/admin/analytics/*` | אורח לא מאומת | שגיאת `401 Unauthorized` `{"error": "Authentication required"}` | `Cache-Control: no-store, private`, `Vary: Cookie` |
| `GET /api/v1/admin/analytics/*` | חשבון Gmail מאומת שאינו הבעלים | שגיאת `403 Forbidden` `{"error": "Admin access required"}` | `Cache-Control: no-store, private`, `Vary: Cookie` |
| `GET /api/v1/admin/analytics/*` | חשבון Gmail מאומת של הבעלים | תגובת `200 OK` עם מטען JSON / CSV | `Cache-Control: no-store, private`, `Vary: Cookie` |

‏**כלל Service Worker (`frontend/public/sw.js:38`)**: יש לשדרג את תנאי העקיפה מ-
`if (request.method !== 'GET' || url.pathname.startsWith('/api/')) return;`
‏אל:
`if (request.method !== 'GET' || url.pathname.startsWith('/api/') || url.pathname.startsWith('/admin/') || url.pathname.startsWith('/share/')) return;`
‏ולקדם את `CACHE_NAME` לערך `'family-vacation-planner-v4'`.

#### ‏נקודות קצה לאנליטיקס אדמין

1. ‏נקודת קצה **`GET /api/v1/admin/analytics/summary?range=30d`** (מקבלת `range=1d|7d|30d|90d` או טווח מפורש `start_date=YYYY-MM-DD&end_date=YYYY-MM-DD`):
```json
{
  "range": { "start_date": "2026-10-30", "end_date": "2026-11-28", "days": 30 },
  "privacy_guarantees": {
    "raw_ip_stored": false,
    "external_scripts": false,
    "analytics_cookies": false,
    "daily_salt_rotation_hours": 24
  },
  "kpis": {
    "unique_visitor_days": 1284,
    "total_searches": 3940,
    "guest_searches": 2522,
    "signed_in_searches": 1418,
    "guest_share_pct": 64.0,
    "signed_in_share_pct": 36.0,
    "zero_result_rate_pct": 14.2,
    "zero_bonus_rate_pct": 19.6,
    "proposals_saved": 312,
    "alerts_created": 148,
    "alerts_triggered": 39
  },
  "daily_searches": [
    { "event_date": "2026-11-28", "total_searches": 142, "guest_searches": 88, "signed_in_searches": 54, "unique_searchers": 49, "zero_result_searches": 18, "zero_bonus_searches": 24 }
  ],
  "airline_mode_split": {
    "frontend_default_mode": "EL_AL_ONLY",
    "frontend_all_airlines_toggle_enabled": false,
    "modes": [
      { "airline_selection_mode": "EL_AL_ONLY", "search_count": 3940, "guest_count": 2522, "signed_in_count": 1418, "share_pct": 100.0 },
      { "airline_selection_mode": "ALL_AIRLINES", "search_count": 0, "guest_count": 0, "signed_in_count": 0, "share_pct": 0.0 }
    ]
  },
  "popular_holidays": [
    { "holiday_bucket": "PESACH", "date_selection_mode": "HOLIDAY_DIRECT_INTENT", "search_count": 1120, "unique_visitors": 412, "zero_bonus_rate_pct": 44.1 }
  ],
  "popular_destinations": [
    { "destination_iata": "ROM", "is_anywhere_bucket": 0, "search_count": 842, "unique_visitors": 319, "share_of_searches_pct": 21.4, "zero_bonus_rate_pct": 52.0 }
  ]
}
```
2. ‏נקודת קצה **`GET /api/v1/admin/analytics/funnel?range=30d`**: מחזירה את מערכי המשפך הסדור והמשפך הגולמי בני 5 השלבים עם שיעורי המרה מחושבים מראש משלב לשלב (`step_conversion_pct`), אחוזי נשירה (`drop_off_pct`), והמרה כוללת מביקור להזמנה (`overall_conversion_pct`), בתוספת פירוט לפי `outbound_target` (`ELAL_BOOKING`, `ELAL_RBD_VERIFY`, `GOOGLE_FLIGHTS`).
3. ‏נקודת קצה **`GET /api/v1/admin/analytics/zero-results?range=30d&limit=25`**: מחזירה שורות מדורגות של `(destination_iata, holiday_code, travel_month, calendar_mode, avg_seated_pax, zero_searches_count, strict_zero_results_count, zero_bonus_seats_count, affected_visitors, last_seen_at)` כדי שבעל האתר יראה מיד אילו קווים/חודשים יש לתעדף בתוסף הסנכרון של כרטיסי הבונוס ל-Chrome/iOS.
4. ‏נקודת קצה **`GET /api/v1/admin/analytics/export.csv?range=30d&dataset=daily|zero_results|funnel`**: מזרימה קובץ CSV בקידוד UTF-8 עם BOM (`Content-Type: text/csv; charset=utf-8`, `Content-Disposition: attachment; filename="breezyflights-analytics-30d.csv"`) המכיל אך ורק שורות אגרגטיביות ללא PII (כולל נטרול הזרקת נוסחאות CSV באמצעות הוספת קידומת לתווים מובילים `=`, `+`, `-`, `@`).

---

## ‏4. חופשות מועדפות שמורות (Shortlist) והמשכיות ללא אובדן נתונים מאורח למחובר (R3 חלק א׳)

### ‏4.1 רשימת מועדפים מבוססת צילום מצב (Snapshot-First) ובדיקה חוזרת של זמינות חיה

‏מכיוון ש-`reconcile_live_bonus_slices()` (`repository.py:1138-1160`) מוחקת שורות מיושנות בטבלת `vacation_option_proposals` ומכיוון שאורחים מבצעים חיפושים עם `persist_results=False`, כל חופשה מועדפת שנשמרת מאחסנת צילום מצב (snapshot) מלא בפורמט JSON (`proposal_snapshot_json`) שממופתח באמצעות טביעת אצבע דטרמיניסטית:
```text
proposal_fingerprint = sha256(
  f"{origin_iata}|{destination_iata}|{departure_date}|{return_date}|"
  f"{outbound_flight_number}|{inbound_flight_number}|{primary_cabin}|{fulfillment_strategy}"
)
```
‏כאשר המשתמש פותח את רשימת המועדפים שלו (`GET /api/v1/favorites?recheck=1`), השרת מלביש עליה סטטוס חי מתוך `elal_bonus_availability` **מבלי לשנות או למחוק את צילום המצב השמור**:
- ‏מצב `DATE_PASSED`: תאריך ההמראה כבר חלף (`departure_date < today_utc`).
- ‏מצב `AVAILABLE`: בשתי שורות ה-`#live` של ההלוך והחזור יש עדיין `>= 2` מושבים (או `>= seated_passengers_count` כאשר הערך הוא `1`) במחלקה הראשית `primary_cabin`.
- ‏מצב `LOW_SEATS`: לפחות במקטע טיסה אחד הזמינות ירדה ל-`1` מושב (או שרק כיוון אחד שמר על מושבי בונוס).
- ‏מצב `SOLD_OUT`: באף אחת מהטיסות השמורות אין כרגע מושבי בונוס בטבלת `elal_bonus_availability` (מפעיל כפתור הנעה לפעולה מהיר בתוך הכרטיס: `"🎯 הפעל צייד בונוס אם ייפתח שוב"`).
- ‏מצב `UNKNOWN`: הטיסה אינה קיימת בחלון המסונכרן הנוכחי של 350 הימים.

### ‏4.2 חוזי API מלאים וגבולות הרשאה

‏כל נקודות הקצה תחת `/api/v1/favorites*` אוכפות `require_session()` (מחזירות `401` לאורח), תיחום בצד השרת לפי `user_id = session["user_id"]` (חסין מפני IDOR; ערך `user_id` מהלקוח מתעלמים ממנו), בדיקת `verify_csrf()` בבקשות `POST`/`PATCH`/`DELETE` (`403` בכישלון), וכן כותרות `Cache-Control: no-store, private` + `Vary: Cookie`.

| שיטה ונתיב | אימות / CSRF | התנהגות, מגבלות וחוזה תגובה |
|---|---|---|
| `GET /api/v1/favorites` | סשן מחובר | פרמטרי שאילתה: `?include_archived=0\|1&recheck=0\|1`. מחזיר `{ "items": [...], "count": N, "max_active": 50, "active_share_links": [...] }`. כל פריט כולל שדות סיכום מפורקים (denormalized), `user_note`, `live_availability_status`, `live_outbound_seats`, `live_inbound_seats` ו-`proposal_snapshot`. |
| `POST /api/v1/favorites` | סשן מחובר + CSRF | גוף הבקשה: `{ "proposal_snapshot": {...}, "user_note": "מלון ליד טרסטוורה?", "source_proposal_id": "..." }`. השרת מאמת סכמה, מגביל `proposal_snapshot_json <= 32 KB`, מנקה `user_note <= 300` תווים (באמצעות `_clean_multiline`), מחשב `proposal_fingerprint`, אוכף תקרה של `50` פריטים פעילים למשתמש (`409 shortlist_limit_reached`), ומבצע upsert לפי `(user_id, proposal_fingerprint)`. פולט אירוע `proposal_saved` בהוספה חדשה. מחזיר `201` (נוצר) או `200` (קיים ועודכן). |
| `PATCH /api/v1/favorites/{id}` | סשן מחובר + CSRF | גוף הבקשה: `{ "user_note": "...", "is_archived": false }`. תחום באמצעות `WHERE id = ? AND user_id = ?` (`404` אם אינו בבעלות המשתמש). מחזיר את הפריט המעודכן. |
| `DELETE /api/v1/favorites/{id}` | סשן מחובר + CSRF | מוחק לצמיתות לפי `WHERE id = ? AND user_id = ?` (`404` אם אינו בבעלות המשתמש). מחזיר `200 {"deleted": true, "id": "..."}`. |
| `POST /api/v1/favorites/share-link` | סשן מחובר + CSRF | גוף הבקשה: `{ "saved_proposal_ids": ["id1", "id2"], "title": "אופציות לפסח 2027", "personal_note": "מה עדיף לך?", "expires_in_days": 30, "locale": "he" }`. מאמת `1..5` מזהים בבעלות המשתמש, מקפיא `snapshot_payload_json` ללא PII כלל (משמיט `user_id`, מייל, יתרות ארנק מועדון ונתוני ילדים), יוצר אסימון בן 32 בתים באמצעות `secrets.token_urlsafe(32)`, שומר רק `sha256_hex(raw_token)` בטבלת `proposal_share_links`, פולט אירוע `proposal_shared`, ומחזיר `201 { "id": "...", "share_url": "https://breezyflights.com/share/<raw_token>", "expires_at": "..." }`. |
| `DELETE /api/v1/favorites/share-links/{id}` | סשן מחובר + CSRF | מגדיר `revoked_at = _now_iso()` היכן ש-`id = ? AND user_id = ?`. מחזיר `200 {"revoked": true}`. |
| `GET /api/v1/share-links/{token}` | **ציבורי (ללא התחברות)** | מחשב `sha256_hex(token)`. דוחה קישורים לא מוכרים, פגי תוקף (`expires_at < now`) או מבוטלים (`revoked_at IS NOT NULL`) עם קוד `404` אחיד (למניעת ניחוש/סריקת אסימונים). מקדם `view_count`, מעדכן `last_viewed_at`, ומחזיר `{ "title", "personal_note", "locale", "created_at", "expires_at", "items": [...] }` עם **אפס מידע מזהה (PII) של הבעלים** וכותרת `Cache-Control: no-store, private`. |
| `GET /share/{token}` | **ציבורי (ללא התחברות)** | נתיב HTML המוגש על ידי `backend/app/main.py` (`Cache-Control: no-store, private`, נעקף על ידי `sw.js`) ומציג את לוח ההשוואה לקריאה בלבד עבור בן/בת הזוג, שנטען מתוך `GET /api/v1/share-links/{token}`. |
| `POST /api/v1/favorites/email-summary` | סשן מחובר + CSRF | גוף הבקשה: `{ "saved_proposal_ids": ["id1", "id2", "id3"], "recipients": ["owner@gmail.com", "partner@gmail.com"], "personal_note": "...", "include_share_link": true, "locale": "he" }`. ברירת המחדל ל-`recipients` היא `[session["user"]["email"]]` אם הושמט; עד `3` נמענים מאומתים; עושה שימוש חוזר ב-`ShareEmailService` (מגבלת קצב `10/hr` למשתמש, סיכום HTML דו-לשוני RTL/LTR מרובה כרטיסים + טקסט רגיל, תיבת יציאה ב-`SMTP_TEST_MODE=1`, וכן `fallback_gmail_compose_url` אם SMTP אינו מוגדר). פולט אירוע `proposal_emailed`. |

### ‏4.3 ארכיטקטורת המשכיות ללא אובדן נתונים מאורח למחובר

‏בבסיס הקוד הקיים, הפונקציה `startGoogleSignIn()` (`frontend/src/app.js:6004-6046`) שומרת רק את `{ adults_count, matmid_points_balance, children }` בתוך `sessionStorage['fvp_pending_oauth_draft']` (עם TTL של 5 דקות) מבלי להעביר `return_to`, והפונקציה `loadInitialData()` (`app.js:6286`) משחזרת זאת רק כאשר `loadedProfile.is_persisted === false` — מה שהיה גורם לאובדן שקט של שמירת מועדף או יצירת התראה שעליהן לחץ משתמש חוזר!

#### ‏מעטפת משודרגת: `sessionStorage['fvp_pending_oauth_intent_v2']`

```json
{
  "version": 2,
  "created_at_ms": 1795892400000,
  "ttl_ms": 600000,
  "profile_draft": {
    "adults_count": 2,
    "matmid_points_balance": 140000,
    "children": [
      { "child_age_years": 9, "framework_type": "ELEMENTARY_4_6", "holiday_extension_mode": "NONE" },
      { "child_age_years": 5, "framework_type": "MUNICIPAL_GAN", "holiday_extension_mode": "NITZANIM_CHAGIM_ONLY" }
    ]
  },
  "search_state": {
    "dateSelectionMode": "HOLIDAY_DIRECT_INTENT",
    "directHolidayCode": "PESACH",
    "directTargetYear": 2027,
    "depDate": null,
    "retDate": null,
    "flexDays": 2,
    "destinations": ["ROM", "ATH"],
    "vacationTypes": ["CITY_BREAK"],
    "weatherFilterMode": "SOFT_PRIORITIZE",
    "minNights": 5,
    "maxNights": 8,
    "bridgeDays": 2,
    "maxWorkdaysOff": null
  },
  "pending_action": {
    "type": "SAVE_FAVORITE",
    "payload": {
      "proposal_snapshot": { "...": "full serialized proposal object" },
      "user_note": "",
      "source_proposal_id": "prop-fco-2027-04-14"
    }
  }
}
```

‏ערכי `pending_action.type` הנתמכים: `SAVE_FAVORITE`, `CREATE_ALERT`, `EMAIL_SUMMARY`, `OPEN_SHARE`.

#### ‏תרשים רצף להמשכיות מקצה לקצה

```text
Guest Browser (Tab)                 Backend (main.py / auth_service / endpoints)         Google OAuth 2.0
       |                                                 |                                       |
       | 1. Clicks [♡ שמירה] / [🔔 הפעלת התראה]          |                                       |
       |    Opens Contextual Value Sheet (not hard wall) |                                       |
       | 2. Clicks [G המשך עם Gmail לשמירה]              |                                       |
       |    - Writes fvp_pending_oauth_intent_v2         |                                       |
       |      to sessionStorage (10-min TTL = 600s)      |                                       |
       | 3. GET /api/v1/auth/google/login?               |                                       |
       |        lang=he&return_to=%2F%3Fresume_intent%3D1|                                       |
       |------------------------------------------------>|                                       |
       |    - sanitize_return_to() validates             |                                       |
       |      '/?resume_intent=1' (<=256 chars, local)   |                                       |
       |    - Stores PKCE S256 + state + return_to       |                                       |
       |<------------------------------------------------|                                       |
       |    302 -> accounts.google.com + fvp_oauth_bind  |                                       |
       | 4. User signs in with Gmail                     |                                       |
       |---------------------------------------------------------------------------------------->|
       |<----------------------------------------------------------------------------------------|
       | 5. GET /api/v1/auth/google/callback?code=...&state=...                                  |
       |------------------------------------------------>|                                       |
       |    - Exchanges code, upserts users, creates     |                                       |
       |      auth_sessions, emits 'gmail_signin' event  |                                       |
       |<------------------------------------------------|                                       |
       |    302 -> /?resume_intent=1                     |                                       |
       |    Set-Cookie: __Host-fvp_session=...           |                                       |
       | 6. App boots loadInitialData():                 |                                       |
       |    - GET /api/v1/auth/session -> authenticated, |                                       |
       |      csrf_token, user.notifications_enabled     |                                       |
       |    - Reads fvp_pending_oauth_intent_v2          |                                       |
       |    - DECOUPLED RESTORE:                         |                                       |
       |      (a) Profile draft saved ONLY if            |                                       |
       |          loadedProfile.is_persisted === false   |                                       |
       |      (b) search_state ALWAYS restored into DOM  |                                       |
       |          (both new AND returning users!)        |                                       |
       |      (c) pending_action ALWAYS executed:        |                                       |
       |          • SAVE_FAVORITE -> POST /api/v1/favorites                                      |
       |          • CREATE_ALERT  -> if notifications_enabled==1: POST /api/v1/alerts            |
       |                             else: open prefilled Alert Consent Sheet (explicit opt-in)  |
       |          • EMAIL_SUMMARY / OPEN_SHARE -> open prefilled Share/Email sheet               |
       |    - Deletes fvp_pending_oauth_intent_v2        |                                       |
       |    - history.replaceState(null, '', '/')        |                                       |
       |    - Shows pine confirmation toast              |                                       |
```

#### ‏כללי התאוששות מכשלים ומקרי קצה

- ‏**תפוגת TTL (`>10 דקות`)**: מוחק באופן נקי את `fvp_pending_oauth_intent_v2` שפג תוקפו ומסיר את `?resume_intent=1` מהכתובת ללא שגיאה.
- ‏**ביטול OAuth / חזרה עם שגיאה**: אם המשתמש מבטל את ההתחברות ב-Google וחוזר אל `/?auth_error=...`, הרשומה `fvp_pending_oauth_intent_v2` נשמרת למשך יתרת ה-TTL כך ש-`search_state` ו-`profile_draft` משוחזרים ישירות בחזרה לסביבת העבודה של האורח!
- ‏**ניקוי בעת התנתקות**: הפונקציה הקיימת `handleSignOut()` (`app.js:6048-6093`) מפעילה את `scrubBrowserClientState()` (`app.js:5965-6002`), שמנקה את `sessionStorage` ו-`localStorage` (ומבטיחה אפס שאריות של כוונת פעולה במכשירים משותפים). במהלך M6a יש לעדכן גם את `scrubBrowserClientState()` (`app.js:5987`) כך שתמחק רשומות `/admin/` ו-`/share/` מתוך `CacheStorage` לצד `/api/`.

---

## ‏5. התראות מייל על מושבי בונוס ("צייד כרטיסי בונוס", saved_alerts) (R3 חלק ב׳)

### ‏5.1 אימות כתובת Gmail וזרימת הסכמה מפורשת ל-`notifications_enabled`

‏כדי לעמוד בערובות הפרטיות שנקבעו ב-`docs/06_gmail_auth_and_privacy_architecture.md:108-110` ולמנוע שליחת מיילים לא רצויים:

1. ‏**נעילה לכתובת Gmail מאומתת**: כל התראה נשלחת אך ורק אל `users.notification_email`, שהשרת נועל לכתובת ה-Gmail המאומתת ב-Google של המשתמש המחובר (`users.email_verified == 1`). כתובות מייל שרירותיות של צד שלישי כנמענים להתראות נדחות (`403`).
2. ‏**אפס הצטרפות שקטה (הסכמה מפורשת אטומית)**:
   - ‏אם משתמש מחובר יוצר התראה (`POST /api/v1/alerts`) בזמן ש-`users.notifications_enabled == 0`:
     - ‏כאשר הבקשה כוללת במפורש `"enable_notifications": true` (מתוך תיבת האישור המסומנת בחלון יצירת ההתראה או בכרטיס הרדאר של 0 מושבי בונוס), השרת מעדכן באופן אטומי `users.notifications_enabled = 1`, מגדיר `award_seat_alerts = true` בתוך `users.notification_preferences_json`, מחתים `notification_consent_updated_at = _now_iso()`, ומכניס את שורת `saved_alerts` בטרנזקציית SQLite אחת.
     - ‏כאשר `"enable_notifications"` מושמט או שווה `false` בזמן ש-`users.notifications_enabled == 0`, השרת דוחה את הבקשה עם `HTTP 409 Conflict` (`{"error_code": "notifications_opt_in_required", "message_he": "נדרש אישור מפורש לקבלת התראות במייל לפני הפעלת צייד הבונוס"}`).
   - ‏סנכרון ממשק דו-כיווני: שינוי המתג `#input-notifications-opt-in` בתוך `#auth-user-panel` (`PUT /api/v1/auth/notifications`, `endpoints.py:1549-1587`) משתקף מיד בסרגל הסטטוס הראשי של לשונית `🎯 צייד בונוס` (ולהפך). אם המשתמש מכבה בהמשך את `notifications_enabled`, שורות `saved_alerts` הקיימות נשמרות ב-SQLite כדי שאף כלל לא יאבד, בעוד שמנוע ההערכה מדלג על השליחה ומתעד `delivery_status = 'SKIPPED_OPT_OUT'`.
3. ‏**הסרה בטוחה בלחיצה אחת לפי RFC 8058 (ללא צורך בהתחברות, מוגן מפני Prefetchers)**:
   - ‏כל שורת התראה מקבלת אסימון ייחודי באורך 32 בתים מ-`secrets.token_urlsafe(32)` שגיבוב ה-SHA-256 שלו נשמר בעמודה `saved_alerts.unsubscribe_token_sha256`.
   - ‏כל מייל התראה כולל כותרות תקניות:
     - ‏כותרת `List-Unsubscribe: <https://breezyflights.com/api/v1/alerts/unsubscribe/<raw_token>>`
     - ‏כותרת `List-Unsubscribe-Post: List-Unsubscribe=One-Click`
   - ‏**נקודת הקצה `POST /api/v1/alerts/unsubscribe/{token}` (השהיה מיידית לפי RFC 8058)**: מטפלת בבקשות `List-Unsubscribe=One-Click` אוטומטיות מלקוחות מייל וכן בשליחת טופס האישור מהדפדפן. מגבבת את האסימון באמצעות `sha256_hex(token)`, מעדכנת `status = 'PAUSED'` בהתראה התואמת (ואם סומן שדה הטופס `scope=all_notifications`, מעדכנת גם `users.notifications_enabled = 0` ומעדכנת את `notification_consent_updated_at`), ומחזירה עמוד אישור נקי בעברית RTL (או `200 OK` עבור לקוחות מייל אוטומטיים) ללא צורך בהתחברות.
   - ‏**נקודת הקצה `GET /api/v1/alerts/unsubscribe/{token}` (עמוד אישור לקריאה בלבד באופן מוחלט)**: לעולם אינה משנה את מצב מסד הנתונים (וכך מונעת מסורקי אבטחת מייל כגון Microsoft Defender SafeLinks, Proofpoint או מציגי תצוגה מקדימה להשהות בשקט התראות פעילות בעת משיכה מקדימה של קישורים). מאמתת את גיבוב ה-SHA-256 של האסימון מול `saved_alerts.unsubscribe_token_sha256` (`404` עבור אסימון לא מוכר) ומציגה עמוד HTML מינימלי לאישור בעברית RTL ללא התחברות (`Cache-Control: no-store, private`) המכיל טופס יחיד `<form method="POST" action="/api/v1/alerts/unsubscribe/<token>">` עם כפתור שליחה **`"כן, השהה התראה זו"`** ותיבת סימון אופציונלית **`"כבה את כל התראות המייל"`** (`name="scope" value="all_notifications"`).

### ‏5.2 חוזי API להתראות וטריגר חיפוש עם 0 מושבי בונוס

#### ‏שדה תוספתי `zero_bonus_alert_suggestion` בתגובת `POST /api/v1/vacations/search`

‏בתוך `POST /api/v1/vacations/search` (`endpoints.py:2068-2210`), לאחר ש-`search_vacations()` מסתיימת, יש לחשב:
```python
bonus_results_count = sum(
    1 for p in proposals
    if p.itinerary is not None and p.itinerary.bonus_direction_coverage != "NONE"
)
```
‏בכל פעם ש-`airline_selection_mode == "EL_AL_ONLY"` וגם `search_elal_bonus_tickets is True` וגם `bonus_results_count == 0` (למעט חיפושים שנחסמו אך ורק בגלל מסנן `max_workdays_off` הדוק מדי), יש לכלול שדה תוספתי ותואם לאחור בתגובת ה-JSON של החיפוש:

```json
{
  "count": 0,
  "proposals": [],
  "zero_bonus_alert_suggestion": {
    "should_prompt": true,
    "reason": "NO_BONUS_SEATS_IN_WINDOW",
    "origin_iata": "TLV",
    "destination_iatas": ["ROM", "ATH"],
    "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
    "holiday_code": "PESACH",
    "target_year": 2027,
    "window_start_date": "2027-04-12",
    "window_end_date": "2027-04-29",
    "min_trip_nights": 5,
    "max_trip_nights": 8,
    "required_seats": 4,
    "preferred_cabins": ["ECONOMY"],
    "allow_split_cabin": true,
    "include_sundor_flights": true,
    "created_from_zero_bonus": true,
    "two_plus_cap_notice_he": "מאגר אל על מדווח עד 2+ מושבים לטיסה — בהתראה ל-4 מושבים נעדכן ברגע שייפתחו 2+ מושבים (או שילוב מחלקות) ונציין אימות מהיר בצ׳ק-אאוט."
  }
}
```

#### ‏נקודות קצה REST להתראות (כולן תחומות לבעלים + CSRF בשינויים)

| שיטה ונתיב | אימות / CSRF | חוזה ומגבלות |
|---|---|---|
| `GET /api/v1/alerts` | סשן מחובר | מחזיר `{ "notifications_enabled": bool, "notification_email": "user@gmail.com", "email_verified": true, "max_active": 15, "alerts": [...] }` עם סיכום השליחה האחרונה עבור כל התראה. |
| `POST /api/v1/alerts` | סשן מחובר + CSRF | מאמת `1..5` יעדים תקינים (IATA/מטרופולין), מרחיב קודי מטרופולין באמצעות `elal_rbd_client.METRO_IATA_EXPANSION` לתוך `expanded_airport_iatas_json` (לדוגמה, `["ROM","ATH"]` → `["FCO","ATH"]`), מאמת `required_seats` (`1..8`), `window_end_date >= today`, תקרה של `15` התראות פעילות למשתמש (`409 alert_limit_reached`), `email_verified == 1`, והסכמה מפורשת של `notifications_enabled` (או `enable_notifications: true`). מתרגם `HOLIDAY_DIRECT_INTENT` (`PESACH` + `2027`) לטווח תאריכים קונקרטי `[window_start_date, window_end_date]` דרך `moe_vacation_windows` / לוח החופשות בעבודה. פולט אירוע `alert_created`. מחזיר `201`. |
| `PATCH /api/v1/alerts/{id}` | סשן מחובר + CSRF | עריכת `status` (`ACTIVE`/`PAUSED`), `required_seats`, `preferred_cabins`, `allow_split_cabin`, `destination_iatas` (תוך חישוב מחדש של `expanded_airport_iatas_json` באמצעות `METRO_IATA_EXPANSION`), `cooldown_hours`, או `alert_name`, תחום לפי `user_id`. |
| `DELETE /api/v1/alerts/{id}` | סשן מחובר + CSRF | מוחק לצמיתות שורת `saved_alerts` (עם מחיקה מדורגת של `alert_deliveries`), תחום לפי `user_id`. |
| `GET /api/v1/alerts/unsubscribe/{token}` | ציבורי (אסימון מגובב, **לקריאה בלבד**) | מאמת גיבוב SHA-256 של האסימון מבלי לשנות את מצב מסד הנתונים (מוגן מפני prefetcher) ומציג עמוד אישור בעברית RTL ללא התחברות עם `<form method="POST">` (`"כן, השהה התראה זו"` + תיבת סימון אופציונלית `"כבה את כל התראות המייל"`). |
| `POST /api/v1/alerts/unsubscribe/{token}` | ציבורי (אסימון מגובב, RFC 8058) | השהיה מיידית בלחיצה אחת לפי RFC 8058 (`status = 'PAUSED'`, ובאופן אופציונלי `scope=all_notifications` המגדיר `users.notifications_enabled = 0`) ללא צורך בהתחברות. |

### ‏5.3 ארכיטקטורת בדיקת התראות עבור סביבת הייצור ב-GCE VM

‏מכיוון ששרת הייצור `family-vacation-planner-vm` מריץ תהליך Python מתמיד יחיד של `ThreadingHTTPServer` + SQLite WAL + `systemd` עם **אפס תלויות ב-Redis/Celery**, ארכיטקטורת הייצור האופטימלית היא תכנון **דו-נתיבי: מונע-אירועים + סריקת ביטחון מחזורית**:

1. ‏**טריגר ראשי — תהליכון רקע (Daemon Thread) מונע-אירועים לאחר סנכרון (השהיה `<5 שניות`, לא חוסם)**:
   - ‏זמינות בונוס חיה נכנסת לייצור אך ורק דרך `POST /api/v1/elal-bonus/sync` (`endpoints.py:1866-2025`, המופעלת על ידי `chrome_extension/content.js` או `ios_safari_userscript/elal_bonus_sync.user.js`).
   - ‏מיד לאחר ש-`POST /api/v1/elal-bonus/sync` מבצעת commit של שורות `#live` חדשות ל-SQLite, היא מכניסה לתור `queue.Queue` פנימי בתהליך פריט עבודה קומפקטי `{touched_destinations, min_date, max_date}` הנצרך על ידי תהליכון רקע יחיד (`AlertEvaluatorWorker`) המופעל מתוך `backend/app/main.py:run_server()`.
   - ‏תגובת ה-HTTP לתוסף Chrome / ל-userscript ב-iOS חוזרת באופן מיידי (`<100ms`), בעוד ש-`AlertEvaluatorWorker` מעריך רק התראות פעילות החופפות למסלולים/תאריכים שסונכרנו כעת ושולח מיילים תואמים בתוך שניות.
2. ‏**טריגר משני — סריקת ביטחון של `systemd` כל 30 דקות (`plan-vacation check-alerts`)**:
   - ‏תת-פקודת CLI חדשה `plan-vacation check-alerts` בקובץ `backend/app/cli/main.py` רצה כל 30 דקות באמצעות טיימר `systemd` ב-Debian (`family-vacation-planner-alerts.timer`):
     1. ‏מסמנת התראות שחלונן חלף (`window_end_date < date('now')`) כ-`status = 'EXPIRED'`.
     2. ‏מעריכה כל התראה במצב `ACTIVE` שערך `last_checked_at` שלה ישן יותר מערך `elal_bonus_availability.fetched_at` העדכני ביותר (מתאוששת בצורה נקייה לאחר הפעלות מחדש של השרת).
     3. ‏מנסה מחדש רשומות `alert_deliveries` במצב `delivery_status = 'FAILED_SMTP'` עם `retry_count < 2` ו-`sent_at <= datetime('now', '-30 minutes')`.
   - ‏משתמשת ב-SQLite WAL + `PRAGMA busy_timeout = 30000` כך שהרצה מקבילית לצד `family-vacation-planner.service` לעולם אינה נתקלת בשגיאות נעילה.

### ‏5.4 אלגוריתם התאמה, תקרת `2+` מושבים של אל על ומניעת כפילויות

#### ‏כיבוד תקרת המושבים `0` / `1` / `2+` של אל על (`elal_rbd_client.py:112-141`)

‏נקודת הקצה `GetRbdAvailability` של אל על מגבילה את מספר המושבים המדווח לכל מחלקה ל-`0`, `1` או `2` (כאשר `2` יחד עם `*_seats_is_two_plus = 1` משמעותו **"2 מושבים או יותר"**). לכן, עבור התראה משפחתית המבקשת `required_seats = 4` (לדוגמה, רומא או אתונה בפסח 2027):
- ‏תנאי SQL נאיבי מסוג `economy_award_seats >= 4` **לעולם לא** היה מוצא התאמה!
- ‏במקום זאת, השירות `AlertMatchingService` מחיל את כלל הדומיין המדויק הבא לכל מקטע טיסה:
  1. ‏**התאמה מדויקת (`required_seats <= 2`)**: בכל מחלקה מועדפת מתקיים `award_seats >= required_seats`.
  2. ‏**התאמת שני מושבים ומעלה (`required_seats >= 3`, מחלקה יחידה)**: בכל מחלקה מועדפת מתקיים `*_seats_is_two_plus = 1` → מסומן `requires_two_plus_verification = True` עם הערת אימות מפורשת בעברית לצ׳ק-אאוט בתוך המייל.
  3. ‏**התאמת פיצול מחלקות (`required_seats >= 3` וגם `allow_split_cabin = 1`)**: סכום המושבים הזמינים על פני מחלקות ה-`preferred_cabins` של ההתראה באותה טיסה (למשל `2+ Economy + 2+ Premium`) הוא `>= min(required_seats, 4)` (או שלפחות בשתי מחלקות יש `2+` מושבים) → מסומן `match_strategy = 'SPLIT_CABIN_BONUS'`.
- ‏**מסננים נוספים**:
  - ‏הרחבת קודי מטרופולין: בעת `POST`/`PATCH /api/v1/alerts`, המערכת מרחיבה את `destination_iatas_json` באמצעות `elal_rbd_client.METRO_IATA_EXPANSION` (`elal_rbd_client.py:39-48`: `ROM` → `FCO`, `LON` → `LHR,LTN`, `NYC` → `JFK,EWR`, `PAR` → `CDG`, `MIL` → `MXP`, `TYO` → `NRT`, `MIA_AREA` → `MIA,FLL`, `KIV` → `RMO`) ושומרת את קודי שדות התעופה בני 3 האותיות ללא כפילויות בעמודה `saved_alerts.expanded_airport_iatas_json` כך שהתאמת המועמדים ב-SQL תעבוד ככתבה גם עבור התראות מטרופולין.
  - ‏מתג סאן דור (Sun d'Or): כאשר `include_sundor_flights = 0`, מוחרגות טיסות עם `operating_carrier = '2U'`.
  - ‏סינון שבת / יום כיפור: כאשר `avoid_shabbat_and_yom_kippur = 1`, מוחרגות טיסות הממריאות או נוחתות במהלך שבת או יום כיפור (`tlv_airport_closed = 1`) תוך שימוש בלוגיקת לוח השנה הקיימת ב-`bonus_planner_service.py`.
  - ‏צימוד הלוך-חזור (`match_direction = 'BOTH_DIRECTIONS'`): מצמד טיסת הלוך (`origin_iata = 'TLV'`, `destination_iata IN expanded_dests`, `direction = 'OUTBOUND'`) עם טיסת חזור (`origin_iata IN expanded_dests`, `destination_iata = 'TLV'`, `direction = 'INBOUND'`) שבהן מתקיים `julianday(inbound.flight_date) - julianday(outbound.flight_date) BETWEEN min_trip_nights AND max_trip_nights`.

#### ‏שאילתת סינון מקדים ברת-הרצה לטיסות מועמדות

```sql
-- [QUERY: alerts_candidate_live_flights]
SELECT
    a.id AS alert_id,
    a.user_id,
    u.notification_email,
    u.notifications_enabled,
    u.email_verified,
    a.required_seats,
    a.match_direction,
    a.allow_split_cabin,
    a.min_trip_nights,
    a.max_trip_nights,
    f.id AS flight_id,
    f.direction,
    f.origin_iata,
    f.destination_iata,
    f.flight_number,
    f.operating_carrier,
    f.flight_date,
    f.departure_time_local,
    f.economy_award_seats,
    f.economy_seats_is_two_plus,
    f.economy_points_per_pax,
    f.premium_award_seats,
    f.premium_seats_is_two_plus,
    f.premium_points_per_pax,
    f.business_award_seats,
    f.business_seats_is_two_plus,
    f.business_points_per_pax
FROM saved_alerts a
JOIN users u ON u.id = a.user_id
JOIN elal_bonus_availability f
  ON f.flight_date BETWEEN a.window_start_date AND a.window_end_date
 AND f.expires_at >= :now_iso
 AND f.source_url LIKE '%#live%'
 AND (a.include_sundor_flights = 1 OR f.operating_carrier != '2U')
 AND (
     (f.direction = 'OUTBOUND' AND f.origin_iata = a.origin_iata AND EXISTS (
         SELECT 1 FROM json_each(a.expanded_airport_iatas_json) jd
         WHERE UPPER(CAST(jd.value AS TEXT)) = f.destination_iata
     ))
     OR
     (f.direction = 'INBOUND' AND a.match_direction != 'OUTBOUND_ONLY' AND f.destination_iata = a.origin_iata AND EXISTS (
         SELECT 1 FROM json_each(a.expanded_airport_iatas_json) jd
         WHERE UPPER(CAST(jd.value AS TEXT)) = f.origin_iata
     ))
 )
WHERE a.status = 'ACTIVE'
  AND a.window_end_date >= :today_date
  AND (
      (f.economy_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(a.preferred_cabins_json) jc WHERE jc.value = 'ECONOMY'))
      OR (f.premium_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(a.preferred_cabins_json) jc WHERE jc.value = 'PREMIUM'))
      OR (f.business_award_seats > 0 AND EXISTS (SELECT 1 FROM json_each(a.preferred_cabins_json) jc WHERE jc.value = 'BUSINESS'))
  )
ORDER BY a.id, f.flight_date ASC;
```

‏*(מכיוון ש-`saved_alerts.expanded_airport_iatas_json` מאחסנת קודי IATA מנורמלים בני 3 אותיות של שדות תעופה שהורחבו דרך `elal_rbd_client.METRO_IATA_EXPANSION` בעת יצירה/עדכון של התראה, התראות מטרופולין כגון `["ROM","ATH"]` תואמות שורות חיות של `FCO`/`ATH` ישירות ב-SQL, בעוד ש-`f.source_url LIKE '%#live%'` מחריג שורות סינתטיות שנזרעו מראש ו-`a.match_direction != 'OUTBOUND_ONLY'` מונע זליגה של מקטעי `INBOUND`.)*

#### ‏כללי מניעת כפילויות, תקופת צינון (Cooldown) ועקיפת שדרוג

1. ‏חישוב טביעת אצבע דטרמיניסטית `match_fingerprint = sha256("|".join(sorted(f"{leg.flight_id}:{leg.seat_tier}" for leg in top_matches[:6])))`.
2. ‏**דילוג** אם `alert.last_matched_fingerprint == match_fingerprint` (זמינות זהה כבר נשלחה במייל).
3. ‏**תקופת צינון (`cooldown_hours`, ברירת מחדל `24`)**: אם `alert.last_notified_at` נמצא בתוך חלון `cooldown_hours`, מדלגים (`SKIPPED_COOLDOWN`) **אלא אם** התרחשה **עקיפת שדרוג (Upgrade Override)**:
   - ‏הכיוון שודרג מכיוון אחד להלוך-חזור (`BOTH_DIRECTIONS`), או
   - ‏דרגת המושבים שודרגה ממושב `1` ל-`2+` מושבים בתאריך שכבר נמצאה בו התאמה קודמת.
4. ‏**בדיקה חוזרת של הסכמה לפני השליחה**: מיד לפני הקריאה ל-`EmailTransport.send()`, מריצים שאילתה מחדש `SELECT notifications_enabled, email_verified, notification_email FROM users WHERE id = ?`. אם אחד מהדגלים הוא `0`, השליחה מבוטלת ונרשם `SKIPPED_OPT_OUT`.

### ‏5.5 אסטרטגיית ספק שליחת המיילים

| מדרגת נפח | מנגנון SMTP מומלץ | תצורה ללא שינוי קוד (`/etc/family_vacation_planner/auth.env`) |
|---|---|---|
| **השקה / נפח נמוך (`<= 50` התראות ביום)** | ספריית התקן הטהורה `smtplib` הקיימת שחולצה מתוך `backend/app/share_email_service.py` תוך שימוש בסיסמת האפליקציה הקיימת של Gmail (`smtp.gmail.com:587` STARTTLS) | כבר מוגדר ומאומת ב-`docs/06_gmail_auth_and_privacy_architecture.md:182-190`. אפס תלויות חדשות או חשבונות ספקים נדרשים ביום הראשון. |
| **צמיחה (`> 50` התראות ביום או מיתוג דומיין מותאם אישית)** | שרת ממסר SMTP טרנזקציוני (**Postmark**, **Brevo**, או **Resend SMTP**) השולח מהכתובת `alerts@breezyflights.com` | החלפה של `SMTP_HOST`, `SMTP_PORT`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_EMAIL` בלבד בקובץ `/etc/family_vacation_planner/auth.env` + פרסום רשומות DNS מסוג `SPF`, `DKIM`, ו-`DMARC` (`p=quarantine`) בדומיין `breezyflights.com`. לא נדרשים שינויי קוד Python כלל. |

---

## ‏6. תצוגת תובנות נתונים למשתמשים ("תובנות וזמינות") (R4)

### ‏6.1 החלטת האינטגרציה ההיברידית והנימוקים

‏אנו מאמצים **תבנית אינטגרציה היברידית (Hybrid Integration Pattern)** המשלבת:
1. ‏**תצוגה ייעודית (`/insights` — "תובנות וזמינות")**: נגישה מתוך `.desktop-zone-nav` ומסרגל המובייל `#mobile-thumb-dock`. מספקת קנבס אנליטי רגוע ברוחב מלא עם שלושה מודולים בעלי תועלת גבוהה: (א) **מטריצת ביקוש ומחסור לחגי ישראל ל-12 חודשים**, (ב) **טבלת מובילים של היעדים והחגים שאוזלים בקצב המהיר ביותר**, ו-(ג) **חלונות ההזדמנות הטובים ביותר ("חלונות הזדמנות")** — כאשר כל שורה ניתנת לפעולה מיידית בלחיצה אחת באמצעות כפתורי **"חפש עכשיו"** או **"🎯 הגדירו התראת בונוס"**.
2. ‏**מיקרו-אותות שקטים בתוך מסך החיפוש (Quiet Inline Search Micro-Signals)**: תגית בודדת שאינה חוסמת את הממשק, מתחת ל-`#select-direct-holiday` / `#destination-multiselect`, המופעלת על-ידי `GET /api/v1/insights/route-signal` ומופיעה אך ורק כאשר אות מחסור או הזדמנות ברמת ביטחון גבוהה חל על הבחירה הנוכחית של המשתמש (לדוגמה, `"🔥 פסח 2027 · חודש שיא ביקוש — מושבי בונוס לרומא (ROM) נגמרים מהר מהממוצע · [לכל התובנות ◂]"`). לעולם אינה חוסמת או מעכבת את ביצוע החיפוש.

### ‏6.2 חוזי API ציבוריים לקריאה בלבד ושמירה במטמון (Caching)

‏שתי נקודות הקצה הן **ציבוריות לקריאה בלבד** (ללא צורך בהתחברות), מחזירות את הכותרת `Cache-Control: public, max-age=300`, ומגובות במטמון זיכרון (in-memory TTL cache) למשך 15 דקות המתעדכן אוטומטית לאחר הרצות הסיכום (rollups) של `bonus_inventory_snapshots`:

- ‏**נקודת קצה `GET /api/v1/insights/overview?horizon_months=12&region=ALL|EUROPE|LONG_HAUL`**
  - ‏מחזירה `data_basis` (`"LIVE_INVENTORY_ONLY"` או `"BLENDED_DEMAND_AND_INVENTORY"`), `last_synced_at`, `k_anonymity_min_visitors: 10`, `monthly_matrix` (12 רשומות מסודרות בפורמט `YYYY-MM` עם `holiday_labels_he`, `demand_index_0_100`, `availability_index_0_100`, `scarcity_tier`: `PEAK|BUSY|MODERATE|OPPORTUNITY`), `depletion_leaderboard` (8 היעדים/חגים המובילים המדורגים לפי ציון משוקלל של לחץ אוזלות בטווח `0–100`), ו-`opportunity_windows` (6 צמדי יעד-חודש המובילים בעלי צפיפות גבוהה של `2+` מושבים ולחץ ביקוש נמוך).
- ‏**נקודת קצה `GET /api/v1/insights/route-signal?destination=ROM&month=2027-04&holiday=PESACH`** *(מקבלת קוד מטרופולין קנוני כגון `ROM`/`LON`/`NYC` או קוד IATA של שדה תעופה חבר כגון `FCO`/`LHR`/`JFK` — שניהם ממופים באופן סימטרי לאותו מטרופולין קנוני)*
  - ‏מחזירה `{ "has_signal": true, "signal_tier": "PEAK_SCARCITY" | "HIGH_OPPORTUNITY" | "NONE", "scarcity_score": 88, "data_basis": "...", "message_he": "...", "message_en": "..." }`.

### ‏6.3 פרטיות (k-Anonymity ברמת `k >= 10`) ושקיפות בהתנעה קרה (Cold-Start) מיום 1

1. ‏**אנונימיות k מחמירה (`k >= 10`)**:
   - ‏לעולם לא נחשפים ספירות חיפושים גולמיות או אחוזים עבור אף קבוצה (bucket) של `(destination_iata, holiday_code, travel_month)` עם פחות מ-`10` מחפשים ייחודיים לפי `visitor_day_hash` בחלון מתגלגל של 30 יום.
   - ‏תשובות ה-API הציבורי מחזירות **מדדים מנורמלים בטווח `0–100` ודרגות סמנטיות** (`חלון הזדמנות` / `רגוע` / `בינוני` / `עומס` / `שיא ביקוש`) במקום מספרים שלמים גולמיים קטנים, ובכך מונעות התקפות הסקה על משתמש בודד (single-user inference attacks).
2. ‏**מנגנון גיבוי שקוף להתנעה קרה מיום 1 (Day-1 Cold-Start Fallback)**:
   - ‏**תנאי**: כאשר בטבלת `usage_events` (`event_type = 'search_executed'`) בחלון מתגלגל של 30 יום יש `< 50` חיפושים בסך הכול או `< 10` מבקרים ייחודיים לפי `visitor_day_hash`, השדה `data_basis` מוגדר אוטומטית ל-`"LIVE_INVENTORY_ONLY"`.
   - ‏**התנהגות**: במקום להציג גרפים ריקים או מספרים מפוברקים, נקודת הקצה מחשבת מחסור אמיתי ל-12 חודשים ישירות משורות `elal_bonus_availability` החיות (אלפי טיסות `#live` חיות לאורך אופק של 350 יום), הפרשי אוזלות שבוע-מול-שבוע מתוך `bonus_inventory_snapshots`, וצפיפות חגי ישראל מתוך `moe_vacation_windows`.
   - ‏**מעבר אוטומטי**: ברגע שמצטברים `>= 50` חיפושים על פני `>= 10` מבקרים יומיים ייחודיים, השדה `data_basis` עובר בצורה חלקה ל-`"BLENDED_DEMAND_AND_INVENTORY"` (שקלול של `55%` מחסור במלאי חי + `45%` ביקוש חיפושים k-אנונימי ושיעור חיפושים ללא מושבי בונוס).

### ‏6.4 שאילתות אגרגציה קונקרטיות ומאומתות לתובנות

#### ‏שאילתה 1 — ציר זמן ל-12 חודשים של החודשים העמוסים ביותר ורמת המחסור

```sql
-- [QUERY: insights_monthly_demand_and_scarcity]
WITH monthly_supply AS (
    SELECT
        substr(flight_date, 1, 7) AS travel_month,
        COUNT(*) AS live_flights_count,
        SUM(CASE WHEN economy_seats_is_two_plus = 1 OR premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END) AS two_plus_flights_count,
        SUM(CASE WHEN economy_award_seats = 0 AND premium_award_seats = 0 AND business_award_seats = 0 THEN 1 ELSE 0 END) AS zero_seat_flights_count
    FROM elal_bonus_availability
    WHERE direction = 'OUTBOUND'
      AND expires_at >= :now_iso
      AND source_url LIKE '%#live%'
      AND substr(flight_date, 1, 7) BETWEEN :start_month AND :end_month
    GROUP BY substr(flight_date, 1, 7)
),
monthly_depletion AS (
    SELECT
        travel_month,
        SUM(sold_out_events_count) AS sold_out_events_30d
    FROM bonus_inventory_snapshots
    WHERE snapshot_date >= :lookback_start_date
      AND travel_month BETWEEN :start_month AND :end_month
    GROUP BY travel_month
),
monthly_demand AS (
    SELECT
        travel_month,
        COUNT(*) AS raw_searches_30d,
        COUNT(DISTINCT visitor_day_hash) AS distinct_visitors_30d,
        SUM(is_zero_bonus_seats) AS zero_bonus_searches_30d
    FROM usage_events
    WHERE event_type = 'search_executed'
      AND event_date >= :lookback_start_date
      AND travel_month BETWEEN :start_month AND :end_month
    GROUP BY travel_month
),
monthly_holidays AS (
    SELECT
        substr(start_date, 1, 7) AS travel_month,
        GROUP_CONCAT(DISTINCT holiday_code) AS holiday_codes_csv
    FROM moe_vacation_windows
    WHERE substr(start_date, 1, 7) BETWEEN :start_month AND :end_month
    GROUP BY substr(start_date, 1, 7)
),
all_months AS (
    SELECT travel_month FROM monthly_supply
    UNION SELECT travel_month FROM monthly_depletion
    UNION SELECT travel_month FROM monthly_demand
    UNION SELECT travel_month FROM monthly_holidays
)
SELECT
    am.travel_month,
    COALESCE(mh.holiday_codes_csv, '') AS holiday_codes_csv,
    COALESCE(ms.live_flights_count, 0) AS live_flights_count,
    COALESCE(ms.two_plus_flights_count, 0) AS two_plus_flights_count,
    COALESCE(mdpl.sold_out_events_30d, 0) AS sold_out_events_30d,
    -- Enforce k-anonymity (k >= 10) before surfacing demand ratios
    CASE WHEN COALESCE(md.distinct_visitors_30d, 0) >= :k_min THEN md.raw_searches_30d ELSE 0 END AS k_safe_searches,
    CASE WHEN COALESCE(md.distinct_visitors_30d, 0) >= :k_min THEN 1 ELSE 0 END AS demand_meets_k_threshold,
    ROUND(
        100.0 * COALESCE(ms.two_plus_flights_count, 0) / NULLIF(COALESCE(ms.live_flights_count, 0), 0),
        1
    ) AS two_plus_availability_pct,
    CASE
        WHEN COALESCE(md.distinct_visitors_30d, 0) >= :k_min
        THEN ROUND(100.0 * COALESCE(md.zero_bonus_searches_30d, 0) / NULLIF(md.raw_searches_30d, 0), 1)
        ELSE NULL
    END AS zero_bonus_search_pct
FROM all_months am
LEFT JOIN monthly_supply ms ON ms.travel_month = am.travel_month
LEFT JOIN monthly_depletion mdpl ON mdpl.travel_month = am.travel_month
LEFT JOIN monthly_demand md ON md.travel_month = am.travel_month
LEFT JOIN monthly_holidays mh ON mh.travel_month = am.travel_month
ORDER BY am.travel_month ASC;
```

#### ‏שאילתה 2 — טבלת מובילים של היעדים והחגים שאוזלים בקצב המהיר ביותר (ציון משוקלל `0–100`)

‏מנרמלת באופן קנוני את ההיצע החי ברמת שדה התעופה (`elal_bonus_availability`), את צילומי המצב המסוכמים יומית (`bonus_inventory_snapshots`) ואת ביקוש החיפושים לאחר הסרת כפילויות (`usage_events`) ביחס **רבים-ליחיד (many-to-1)** דרך `airport_to_metro` (ההופכי המדויק של `METRO_IATA_EXPANSION` בקובץ `backend/app/providers/elal_rbd_client.py:39-48` — 11 צמדי שדות תעופה על פני כל 8 המטרופולינים), ומאחדת מטרופולינים מרובי שדות תעופה (`NYC`, `LON`, `MIA_AREA`) לשורת יעד קנונית אחת התואמת לממשק המשתמש בסעיף 7.5 (`רומא (ROM)`, `ניו יורק (NYC)`) ללא דירוגי רפאים של שדות תעופה משניים וללא ספירה כפולה של ביקוש:

```sql
-- [QUERY: insights_depletion_leaderboard]
WITH airport_to_metro(airport_iata, canonical_code) AS (
    VALUES
        ('JFK', 'NYC'), ('EWR', 'NYC'),
        ('LHR', 'LON'), ('LTN', 'LON'),
        ('CDG', 'PAR'),
        ('MXP', 'MIL'),
        ('FCO', 'ROM'),
        ('NRT', 'TYO'),
        ('MIA', 'MIA_AREA'), ('FLL', 'MIA_AREA'),
        ('RMO', 'KIV')
),
dest_supply AS (
    SELECT
        COALESCE(am.canonical_code, UPPER(TRIM(eba.destination_iata))) AS destination_iata,
        substr(eba.flight_date, 1, 7) AS travel_month,
        COUNT(*) AS live_flights,
        SUM(CASE WHEN eba.economy_seats_is_two_plus = 1 OR eba.premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END) AS two_plus_flights
    FROM elal_bonus_availability eba
    LEFT JOIN airport_to_metro am
      ON am.airport_iata = UPPER(TRIM(eba.destination_iata))
    WHERE eba.direction = 'OUTBOUND'
      AND eba.expires_at >= :now_iso
      AND eba.source_url LIKE '%#live%'
      AND substr(eba.flight_date, 1, 7) BETWEEN :start_month AND :end_month
    GROUP BY COALESCE(am.canonical_code, UPPER(TRIM(eba.destination_iata))), substr(eba.flight_date, 1, 7)
),
dest_snapshots_daily AS (
    SELECT
        bis.snapshot_date,
        COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))) AS destination_iata,
        bis.travel_month,
        SUM(bis.active_flights_count) AS daily_active_flights,
        SUM(bis.sold_out_events_count) AS daily_sold_out_events
    FROM bonus_inventory_snapshots bis
    LEFT JOIN airport_to_metro am
      ON am.airport_iata = UPPER(TRIM(bis.destination_iata))
    WHERE bis.snapshot_date >= :lookback_start_date
      AND bis.travel_month BETWEEN :start_month AND :end_month
    GROUP BY
        bis.snapshot_date,
        COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))),
        bis.travel_month
),
dest_snapshot_holidays AS (
    SELECT
        destination_iata,
        travel_month,
        holiday_code AS peak_holiday_code
    FROM (
        SELECT
            COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))) AS destination_iata,
            bis.travel_month,
            UPPER(TRIM(bis.holiday_code)) AS holiday_code,
            ROW_NUMBER() OVER (
                PARTITION BY COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))), bis.travel_month
                ORDER BY SUM(bis.sold_out_events_count) DESC, SUM(bis.active_flights_count) DESC, UPPER(TRIM(bis.holiday_code)) ASC
            ) AS rn
        FROM bonus_inventory_snapshots bis
        LEFT JOIN airport_to_metro am
          ON am.airport_iata = UPPER(TRIM(bis.destination_iata))
        WHERE bis.snapshot_date >= :lookback_start_date
          AND bis.travel_month BETWEEN :start_month AND :end_month
          AND TRIM(bis.holiday_code) != ''
        GROUP BY
            COALESCE(am.canonical_code, UPPER(TRIM(bis.destination_iata))),
            bis.travel_month,
            UPPER(TRIM(bis.holiday_code))
    )
    WHERE rn = 1
),
dest_snapshots AS (
    SELECT
        d.destination_iata,
        d.travel_month,
        COALESCE(MAX(h.peak_holiday_code), '') AS peak_holiday_code,
        SUM(d.daily_sold_out_events) AS sold_out_events_30d,
        MAX(d.daily_active_flights) AS peak_active_flights
    FROM dest_snapshots_daily d
    LEFT JOIN dest_snapshot_holidays h
      ON h.destination_iata = d.destination_iata AND h.travel_month = d.travel_month
    GROUP BY d.destination_iata, d.travel_month
),
expanded_demand_events AS (
    SELECT DISTINCT
        ue.id AS event_id,
        COALESCE(am.canonical_code, UPPER(TRIM(CAST(je.value AS TEXT)))) AS destination_iata,
        ue.travel_month,
        COALESCE(NULLIF(UPPER(TRIM(ue.holiday_code)), ''), '') AS holiday_code,
        ue.visitor_day_hash,
        ue.is_zero_bonus_seats
    FROM usage_events ue
    JOIN json_each(
        CASE
            WHEN ue.destinations_json IS NOT NULL
             AND json_valid(ue.destinations_json)
             AND json_type(ue.destinations_json) = 'array'
             AND json_array_length(ue.destinations_json) > 0
            THEN ue.destinations_json
            WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
            THEN json_array(UPPER(TRIM(ue.destination_iata)))
            ELSE '[]'
        END
    ) je
    LEFT JOIN airport_to_metro am
      ON am.airport_iata = UPPER(TRIM(CAST(je.value AS TEXT)))
    WHERE ue.event_type = 'search_executed'
      AND ue.event_date >= :lookback_start_date
      AND ue.travel_month BETWEEN :start_month AND :end_month
      AND UPPER(TRIM(CAST(je.value AS TEXT))) NOT IN ('', 'ANYWHERE')
),
dest_demand AS (
    SELECT
        destination_iata,
        travel_month,
        COALESCE(MAX(NULLIF(holiday_code, '')), '') AS top_holiday_code,
        COUNT(DISTINCT event_id) AS searches_30d,
        COUNT(DISTINCT visitor_day_hash) AS distinct_visitors_30d,
        SUM(is_zero_bonus_seats) AS zero_bonus_searches_30d
    FROM expanded_demand_events
    GROUP BY destination_iata, travel_month
),
all_routes AS (
    SELECT destination_iata, travel_month FROM dest_supply
    UNION SELECT destination_iata, travel_month FROM dest_snapshots
    UNION SELECT destination_iata, travel_month FROM dest_demand
),
scored AS (
    SELECT
        ar.destination_iata,
        ar.travel_month,
        COALESCE(NULLIF(dd.top_holiday_code, ''), NULLIF(dsn.peak_holiday_code, ''), '') AS holiday_code,
        COALESCE(ds.live_flights, 0) AS live_flights,
        COALESCE(ds.two_plus_flights, 0) AS two_plus_flights,
        COALESCE(dsn.sold_out_events_30d, 0) AS sold_out_events_30d,
        CASE WHEN COALESCE(dd.distinct_visitors_30d, 0) >= :k_min THEN 1 ELSE 0 END AS demand_meets_k,
        -- Inventory scarcity component (0-100): low 2+ ratio (100% when 0 live flights) + sold-out velocity
        MIN(100.0,
            (100.0 - COALESCE(100.0 * COALESCE(ds.two_plus_flights, 0) / NULLIF(COALESCE(ds.live_flights, 0), 0), 0.0)) * 0.65
            + MIN(100.0, COALESCE(
                100.0 * COALESCE(dsn.sold_out_events_30d, 0)
                / NULLIF(MAX(COALESCE(dsn.peak_active_flights, 0), COALESCE(dsn.sold_out_events_30d, 0)), 0),
                0.0
            )) * 0.35
        ) AS inventory_scarcity_score,
        -- Demand pressure component (0-100, applied only when k >= 10)
        CASE
            WHEN COALESCE(dd.distinct_visitors_30d, 0) >= :k_min
            THEN MIN(100.0, COALESCE(100.0 * dd.zero_bonus_searches_30d / NULLIF(dd.searches_30d, 0), 0.0))
            ELSE NULL
        END AS zero_bonus_demand_score
    FROM all_routes ar
    LEFT JOIN dest_supply ds
      ON ds.destination_iata = ar.destination_iata AND ds.travel_month = ar.travel_month
    LEFT JOIN dest_snapshots dsn
      ON dsn.destination_iata = ar.destination_iata AND dsn.travel_month = ar.travel_month
    LEFT JOIN dest_demand dd
      ON dd.destination_iata = ar.destination_iata AND dd.travel_month = ar.travel_month
)
SELECT
    destination_iata,
    travel_month,
    holiday_code,
    live_flights,
    two_plus_flights,
    sold_out_events_30d,
    demand_meets_k,
    ROUND(
        CASE
            WHEN zero_bonus_demand_score IS NOT NULL
            THEN (inventory_scarcity_score * 0.55) + (zero_bonus_demand_score * 0.45)
            ELSE inventory_scarcity_score
        END,
        1
    ) AS depletion_pressure_score
FROM scored
WHERE live_flights > 0 OR sold_out_events_30d > 0 OR demand_meets_k = 1
ORDER BY depletion_pressure_score DESC, sold_out_events_30d DESC
LIMIT 10;
```

#### ‏שאילתה 3 — חלונות ההזדמנות הטובים ביותר ("חלונות הזדמנות")

‏מיישמת את אותה נורמליזציה קנונית ביחס רבים-ליחיד דרך `airport_to_metro` כך שמטרופולינים מרובי שדות תעופה (`NYC`, `LON`, `MIA_AREA`) מסכמים את ההיצע המשולב של `2+` מושבים מול ביקוש מטרופוליני נקי מכפילויות, ללא שורות כפולות וללא ניפוח של פי 2 ב-`congestion_ratio`:

```sql
-- [QUERY: insights_opportunity_windows]
WITH airport_to_metro(airport_iata, canonical_code) AS (
    VALUES
        ('JFK', 'NYC'), ('EWR', 'NYC'),
        ('LHR', 'LON'), ('LTN', 'LON'),
        ('CDG', 'PAR'),
        ('MXP', 'MIL'),
        ('FCO', 'ROM'),
        ('NRT', 'TYO'),
        ('MIA', 'MIA_AREA'), ('FLL', 'MIA_AREA'),
        ('RMO', 'KIV')
),
supply_by_route AS (
    SELECT
        COALESCE(am.canonical_code, UPPER(TRIM(eba.destination_iata))) AS destination_iata,
        substr(eba.flight_date, 1, 7) AS travel_month,
        COUNT(*) AS live_flights,
        SUM(CASE WHEN eba.economy_seats_is_two_plus = 1 OR eba.premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END) AS two_plus_flights,
        MIN(COALESCE(eba.economy_points_per_pax, eba.premium_points_per_pax)) AS min_points_one_way
    FROM elal_bonus_availability eba
    LEFT JOIN airport_to_metro am
      ON am.airport_iata = UPPER(TRIM(eba.destination_iata))
    WHERE eba.direction = 'OUTBOUND'
      AND eba.expires_at >= :now_iso
      AND eba.source_url LIKE '%#live%'
      AND substr(eba.flight_date, 1, 7) BETWEEN :start_month AND :end_month
    GROUP BY COALESCE(am.canonical_code, UPPER(TRIM(eba.destination_iata))), substr(eba.flight_date, 1, 7)
    HAVING two_plus_flights >= :min_two_plus_flights
),
expanded_demand_events AS (
    SELECT DISTINCT
        ue.id AS event_id,
        COALESCE(am.canonical_code, UPPER(TRIM(CAST(je.value AS TEXT)))) AS destination_iata,
        ue.travel_month,
        ue.visitor_day_hash
    FROM usage_events ue
    JOIN json_each(
        CASE
            WHEN ue.destinations_json IS NOT NULL
             AND json_valid(ue.destinations_json)
             AND json_type(ue.destinations_json) = 'array'
             AND json_array_length(ue.destinations_json) > 0
            THEN ue.destinations_json
            WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
            THEN json_array(UPPER(TRIM(ue.destination_iata)))
            ELSE '[]'
        END
    ) je
    LEFT JOIN airport_to_metro am
      ON am.airport_iata = UPPER(TRIM(CAST(je.value AS TEXT)))
    WHERE ue.event_type = 'search_executed'
      AND ue.event_date >= :lookback_start_date
      AND ue.travel_month BETWEEN :start_month AND :end_month
      AND UPPER(TRIM(CAST(je.value AS TEXT))) NOT IN ('', 'ANYWHERE')
),
demand_by_route AS (
    SELECT
        destination_iata,
        travel_month,
        COUNT(DISTINCT event_id) AS searches_30d,
        COUNT(DISTINCT visitor_day_hash) AS distinct_visitors_30d
    FROM expanded_demand_events
    GROUP BY destination_iata, travel_month
)
SELECT
    s.destination_iata,
    s.travel_month,
    s.live_flights,
    s.two_plus_flights,
    ROUND(100.0 * s.two_plus_flights / NULLIF(s.live_flights, 0), 1) AS two_plus_share_pct,
    s.min_points_one_way,
    CASE
        WHEN COALESCE(d.distinct_visitors_30d, 0) >= :k_min
        THEN ROUND(1.0 * d.searches_30d / NULLIF(s.two_plus_flights, 0), 2)
        ELSE 0.0
    END AS congestion_ratio
FROM supply_by_route s
LEFT JOIN demand_by_route d
  ON d.destination_iata = s.destination_iata AND d.travel_month = s.travel_month
ORDER BY two_plus_share_pct DESC, congestion_ratio ASC, s.two_plus_flights DESC
LIMIT 6;
```

#### ‏שאילתה 4 — מיקרו-אות הקשרי למסלול (`GET /api/v1/insights/route-signal`)

‏מקבלת קוד מטרופולין המוצג למשתמש (`ROM`, `LON`, `NYC`, `PAR`, `MIL`, `TYO`, `MIA_AREA`, `KIV`) או קוד IATA מדויק בן 3 אותיות של שדה תעופה (`FCO`, `LHR`, `LTN`, `JFK`, `EWR`, `ATH`), ממפה תחילה את `:destination_iata` אל `target_canonical` באמצעות מיפוי רבים-ליחיד של `airport_to_metro` (וגוזרת את כל שדות התעופה החברים `target_airports` וקודי הביקוש `target_demand_codes` באופן סימטרי כך ש-`'LON'`/`'LHR'`/`'LTN'`, `'NYC'`/`'JFK'`/`'EWR'`, ו-`'ROM'`/`'FCO'` מחזירים היצע וביקוש זהים ב-100%), עוטפת את כל הסכומים ב-`COALESCE(..., 0)`, ואוכפת הסתרת k-anonymity ברמת SQL לפי `k >= :k_min` בהתאמה לשאילתות 1–3:

```sql
-- [QUERY: insights_route_signal]
WITH airport_to_metro(airport_iata, canonical_code) AS (
    VALUES
        ('JFK', 'NYC'), ('EWR', 'NYC'),
        ('LHR', 'LON'), ('LTN', 'LON'),
        ('CDG', 'PAR'),
        ('MXP', 'MIL'),
        ('FCO', 'ROM'),
        ('NRT', 'TYO'),
        ('MIA', 'MIA_AREA'), ('FLL', 'MIA_AREA'),
        ('RMO', 'KIV')
),
target_canonical AS (
    SELECT COALESCE(
        (SELECT canonical_code FROM airport_to_metro WHERE airport_iata = UPPER(TRIM(:destination_iata))),
        UPPER(TRIM(:destination_iata))
    ) AS canonical_code
),
target_airports AS (
    SELECT am.airport_iata
    FROM airport_to_metro am
    JOIN target_canonical tc ON tc.canonical_code = am.canonical_code
    UNION
    SELECT tc.canonical_code AS airport_iata
    FROM target_canonical tc
    WHERE NOT EXISTS (
        SELECT 1 FROM airport_to_metro am WHERE am.canonical_code = tc.canonical_code
    )
),
target_demand_codes AS (
    SELECT canonical_code AS code FROM target_canonical
    UNION
    SELECT airport_iata AS code FROM target_airports
),
route_supply AS (
    SELECT
        COUNT(*) AS live_flights,
        COALESCE(SUM(CASE WHEN economy_seats_is_two_plus = 1 OR premium_seats_is_two_plus = 1 THEN 1 ELSE 0 END), 0) AS two_plus_flights
    FROM elal_bonus_availability
    WHERE direction = 'OUTBOUND'
      AND UPPER(TRIM(destination_iata)) IN (SELECT airport_iata FROM target_airports)
      AND substr(flight_date, 1, 7) = :travel_month
      AND expires_at >= :now_iso
      AND source_url LIKE '%#live%'
),
route_snapshots AS (
    SELECT COALESCE(SUM(sold_out_events_count), 0) AS sold_out_events_30d
    FROM bonus_inventory_snapshots
    WHERE UPPER(TRIM(destination_iata)) IN (SELECT airport_iata FROM target_airports)
      AND travel_month = :travel_month
      AND snapshot_date >= :lookback_start_date
),
matched_demand_events AS (
    SELECT DISTINCT
        ue.id AS event_id,
        ue.visitor_day_hash,
        ue.is_zero_bonus_seats
    FROM usage_events ue
    JOIN json_each(
        CASE
            WHEN ue.destinations_json IS NOT NULL
             AND json_valid(ue.destinations_json)
             AND json_type(ue.destinations_json) = 'array'
             AND json_array_length(ue.destinations_json) > 0
            THEN ue.destinations_json
            WHEN ue.destination_iata IS NOT NULL AND TRIM(ue.destination_iata) != ''
            THEN json_array(UPPER(TRIM(ue.destination_iata)))
            ELSE '[]'
        END
    ) je
    WHERE ue.event_type = 'search_executed'
      AND ue.travel_month = :travel_month
      AND ue.event_date >= :lookback_start_date
      AND UPPER(TRIM(CAST(je.value AS TEXT))) IN (SELECT code FROM target_demand_codes)
),
route_demand AS (
    SELECT
        COUNT(DISTINCT event_id) AS searches_30d,
        COUNT(DISTINCT visitor_day_hash) AS raw_distinct_visitors_30d,
        COALESCE(SUM(is_zero_bonus_seats), 0) AS raw_zero_bonus_searches_30d
    FROM matched_demand_events
)
SELECT
    tc.canonical_code AS destination_iata,
    :travel_month AS travel_month,
    rs.live_flights,
    rs.two_plus_flights,
    rsn.sold_out_events_30d,
    CASE WHEN rd.raw_distinct_visitors_30d >= :k_min THEN 1 ELSE 0 END AS demand_meets_k,
    CASE WHEN rd.raw_distinct_visitors_30d >= :k_min THEN rd.raw_distinct_visitors_30d ELSE 0 END AS distinct_visitors_30d,
    CASE WHEN rd.raw_distinct_visitors_30d >= :k_min THEN rd.raw_zero_bonus_searches_30d ELSE 0 END AS zero_bonus_searches_30d,
    CASE
        WHEN rd.raw_distinct_visitors_30d >= :k_min
        THEN ROUND(100.0 * rd.raw_zero_bonus_searches_30d / NULLIF(rd.searches_30d, 0), 1)
        ELSE NULL
    END AS zero_bonus_search_pct
FROM target_canonical tc
CROSS JOIN route_supply rs
CROSS JOIN route_snapshots rsn
CROSS JOIN route_demand rd;
```

---

## ‏7. אפיון עיצוב UI/UX לפי /frontend-design ו-Hebrew RTL (R5)

‏אפיון זה מיישם בקפדנות את הקובץ `/usr/local/google/home/yonibudovsky/.gemini/config/skills/frontend-design/SKILL.md`: עיגון כל החלטה בעולם הקונקרטי של המוצר, עבודה בשני סבבי ביקורת מפורשים לסילוק תבניות גנריות, ביסוס מערכת אסימוני צבע קומפקטית של 6 קודי Hex ו-3 תפקידי טיפוגרפיה דו-לשוניים, השקעת תעוזה ויזואלית באלמנט חתימה מוצדק אחד לכל משטח, וכתיבת מיקרו-קופי עברי בהיר בלשון פעילה מנקודת המבט של המטייל בצד שלו של המסך.

### ‏7.1 עיגון בנושא המוצר ומערכת העיצוב הוויזואלית

- ‏**הנושא הקונקרטי**: מערכת **breezyflights** (`family_vacation_planner`) — מתכנן חופשות ישראלי עצמאי למשפחות ולמקומות עבודה, המצליב את לוחות החופשות של משרד החינוך / המשק הישראלי עם זמינות מושבי הבונוס של מועדון הנוסע המתמיד של אל על מנתב״ג (`TLV`).
- ‏**קהל היעד והמשימה המרכזית**:
  - ‏**מטיילים (עברית RTL כברירת מחדל, עם מעבר ל-EN/LTR)**: השוואה ונעילה של חופשות משפחתיות או גשרים בעלי ערך גבוה, שיתוף רשימת מועדפים עם בן/בת הזוג, וקבלת התראה ברגע שנפתחים מושבי בונוס שקשה למצוא — מבלי לבזבז ימי עבודה ומבלי לאבד את הקשר החיפוש במהלך ההתחברות.
  - ‏**בעל האתר (ניהול פרטי)**: אבחון ביקוש, חיכוך של אפס מושבי בונוס, והמרה מביקור להזמנה בתוך פחות מ-15 שניות במחשב או בנייד.
- ‏**הכיוון הוויזואלי והחפצים הפיזיים**: הרמוניה עם המשלב הכפול הקיים בבסיס הקוד והעמקתו:
  1. ‏**משטח יום למטייל — "סקיילייט טרמינל 3 בנתב״ג וסיפון טיסה ים-תיכוני"** (`app.css:7-76`): קנבס אבן גיר בהירה ופריכה, כרטיסי הצעה בסגנון כרטיס עלייה למטוס עם שולי תלישה מחוררים וחצאי עיגול, פתקי מזוודה בכתב יד ורצועות רדאר ענבריות למעקב.
  2. ‏**קונסולת ניהול פרטית — "טלמטריית מגדל פיקוח לילי (ATC Night-Deck)"** (`app.css:3845-4275`): סיפון טיסה כחול-צי עמוק (`#0B1F3A`), מסגור דקיק בפליז מתמיד, וספרות טלמטריה טבלאיות חדות בסגנון לוח טיסות מתהפך (split-flap).

#### ‏מערכת אסימוני צבע קומפקטית בת 6 קודי Hex (הרחבת `:root` בקובץ `frontend/src/styles/app.css:7-76, 135-144`)

| תפקיד | אסימון וקוד Hex | שימוש על פני משטחי M6 |
|---|---|---|
| **1. קנבס יום (Daylight Canvas)** | `--canvas-limestone: #F2F5F9` | קנבס עמוד עבור `/insights` ו-`/share/<token>`; רקע מסילת מגירת התיקייה (Dossier Drawer). |
| **2. משטח עלייה למטוס (Boarding Surface)** | `--surface-boarding: #FFFFFF` | כרטיסי הצעות, שובר מועדפים, מטריצת השוואה, כרטיסי מטריצת תובנות ותצוגת שיתוף לבן/בת זוג (רצועות תעריף/הערות שקועות משתמשות ב-`--surface-recessed: #E8EEF6`). |
| **3. דיו סיפון טיסה / ATC כהה** | `--ink-flightdeck: #0B1F3A` | טיפוגרפיה ראשית על משטחי יום; הקנבס הראשי של `/admin/analytics` (לוחות הגבהה כהים מדורגים: `--atc-panel: #102849`, `--atc-strip: #163661`, קו הפרדה דקיק `rgba(198,122,18,0.38)`). |
| **4. תכלת-כחול אל על (El Al Azure)** | `--azure-elal: #1452A6` | כפתורי פעולה ראשיים (CTAs), לשוניות פעילות, עמודות ביקוש חיפושים ב-`/insights`, טבעות פוקוס (`--azure-tint: #EAF1FB`, `--azure-border: #B8CFF0`). |
| **5. פליז מתמיד / שמש (Matmid Brass / Sun)** | `--brass-matmid: #C67A12` / `--thai-marigold-sun: #F5B841` | תג שמירה במועדפים (`♥ שמור`), סדרת חיפושי משתמשים מחוברים, מסגרת כרטיס רדאר הבונוס, הדגשות כתר הניהול (`--brass-tint: #FEF5E7`, `--brass-border: #F3CE8E`). |
| **6. אורן גשר (+ אלמוג מחסור)** | `--pine-bridge: #0C7A60` | זמינות בריאה של `2+` מושבים, תא מנצח במטריצת ההשוואה, טוסטים לאישור המרה ושמירה (`--pine-tint: #E7F7F2`). **שמור אך ורק למחסור/חיכוך/נטישות**: `--thai-lotus-coral: #F27D65` (בסיפון כהה) / `--danger-ink: #991B1B` (במצב יום). |

#### ‏שלושה תפקידי טיפוגרפיה דו-לשוניים קיימים (אפס הורדות פונטים חדשות)

- ‏**כותרות ותצוגה (`--font-display`)**: `"Rubik", "Plus Jakarta Sans", system-ui` (`700–800`, ריווח אותיות `-0.02em`) — כותרות תצוגה, כותרות תזה ומספרי KPI מרכזיים.
- ‏**טקסט גוף (`--font-body`)**: `"Heebo", "Inter", system-ui` (`400–600`, גודל בסיס `15px`, גובה שורה `1.48`, גודל תג מינימלי `--fs-tag: 0.81rem` ≈ `12.15px`) — טקסט ממשק עברי בלשון פעילה והערות.
- ‏**טלמטריה (`--font-mono`)**: `"JetBrains Mono", "FVP Telemetry Fallback", "Heebo", "Inter"` (`app.css:80-92`, כאשר `FVP Telemetry Fallback` מחריג את טווח היוניקוד העברי `U+0590-05FF` כך שאותיות עבריות לעולם לא יוצגו בפונט monospace). מוצמד תמיד אל `.num { font-variant-numeric: tabular-nums; }` ואל `dir="ltr"` מפורש עם `unicode-bidi: isolate` עבור קודי IATA, תאריכים, ספירות מושבים, אחוזים וכתובות מייל.

#### ‏משמעת תרשימים ללא תלות בנייה (Zero-Build) ואנימציה

- ‏**תרשימים**: אפס ספריות JS חיצוניות לתרשימים. כל התרשימים מרונדרים כ-`<svg>` מוטמע, חד ורספונסיבי (`viewBox` + תוויות ARIA סמנטיות + אזורי פגיעה הניתנים למיקוד מקלדת) וכעמודות פרופורציה מבוססות CSS Grid.
- ‏**תנועה ואנימציה**: מיקרו-אינטראקציה מתוזמרת אחת לכל משטח, המכבדת בקפדנות את `@media (prefers-reduced-motion: reduce)` (`app.css:6393-6400`):
  - ‏**אנליטיקת ניהול**: התייצבות רוחב ושקיפות עמודות ב-`180ms` בעת החלפת טווח תאריכים.
  - ‏**מועדפים והתראות**: גלישת כניסה מימין-לשמאל של מגירת התיקייה ב-`220ms cubic-bezier(0.22, 1, 0.36, 1)` + לחיצת חותמת סימנייה חדה (`scale(0.94) → 1`) בלחיצה על `♥ שמור`.
  - ‏**תובנות נתונים**: הדגשה צולבת (cross-highlight) המקשרת תא חודש במעבר עכבר/פוקוס במטריצת 12 החודשים לשורות היעדים התואמות מתחתיה.

### ‏7.2 ביקורת עיצוב דו-שלבית (תהליך `/frontend-design`)

| משטח | סבב 1 (טיוטה גנרית שנדחתה) | מדוע סבב 1 נכשל בביקורת `/frontend-design` | סבב 2 (העיצוב הייחודי שאומץ) |
|---|---|---|---|
| **משטח 1: אנליטיקת ניהול פרטית (`/admin/analytics`)** | 6 כרטיסי KPI שווים + עמודות משפך אנכיות גנריות + תרשים עוגה למצב חברות תעופה. | אינו מובחן מלוחות מחוונים גנריים של SaaS; תרשים עוגה מבזבז מקום כאשר `EL_AL_ONLY` הוא `100%`; מתנגש עם `#admin-bonus-sync-panel` הקיים. | **קונסולת טלמטריית מגדל פיקוח לילי (ATC Night-Deck)**: מרחיבה את השפה הוויזואלית של סיפון הטיסה `#0B1F3A`; **אלמנט חתימה**: **מסלול משפך יציאה אופקי RTL בן 5 שערים** בסגנון שערי עלייה למטוס עם תגי נשירה בין-שעריים (`-22%`) + רצועת מונים בסגנון לוח מתהפך + פס יחס מקוטע אופקי קומפקטי עבור `EL_AL_ONLY` מול `ALL_AIRLINES` עם הערת ברירת מחדל כנה. |
| **משטח 2: מועדפים, שיתוף לבן/בת זוג והתראות מושבי בונוס** | עמוד `/favorites` נפרד + עמוד `/alerts` נפרד + חומת התחברות במודאל גנרי. | קוטע את הרצף מתוצאות החיפוש; מאלץ ניווט חוזר; חומת התחברות מרגישה מענישה במקום מסייעת; משאיר את `.awaiting-flights-scrim` כמבוי סתום. | **תיקיית חופשה מחוררת ורדאר בונוס**: מגירת תיקייה צדדית אחודה ב-RTL (`♥ מועדפים` \| `🎯 צייד בונוס`) ממש לצד התוצאות, שוברי עלייה למטוס מיניאטוריים מחוררים עם פתקי מזוודה מוטמעים, מטריצת השוואה עם הדגשת תאים מנצחים, לוח שיתוף לבן/בת זוג ללא התחברות ב-`/share/<token>`, גיליון ערך הקשרי למעבר Gmail ללא אובדן הקשר, ו**כרטיס רדאר 0 מושבי בונוס** ענברי המותקן ישירות בתוך `.awaiting-flights-scrim`. |
| **משטח 3: תובנות נתונים למשתמש (`/insights` + אותות משולבים)** | עמוד "סטטיסטיקות" שיווקי עצמאי עם תגים דקורטיביים `01 / 02 / 03` ותרשימי עמודות גנריים. | מספור דקורטיבי `01 / 02 / 03` משדר רצף כוזב; מנותק מהחלטות תכנון חופשה פעילות; קורס ביום הראשון כשמספר החיפושים נמוך. | **גישה היברידית: לוח `/insights` ייעודי + אותות מיקרו שקטים בחיפוש**: **אלמנט חתימה**: **מטריצת ביקוש ומחסור ל-12 חודשי חגים ישראליים** המעוגנת בחגים אמיתיים (`פסח`, `סוכות`, `חנוכה`, `החופש הגדול`), בשילוב **טבלת היעדים שאוזלים הכי מהר**, **חלונות הזדמנות**, לולאות חיפוש/התראה בלחיצה אחת, וגילוי נאות שקוף של מלאי חי במצב התחלה (Day-1 cold-start). |

---

### ‏7.3 משטח 1 — לוח אנליטיקת ניהול פרטי (`/admin/analytics`)

#### ‏נקודות כניסה בניווט וגבולות גישה

- ‏מוצג **אך ורק** כאשר `state.auth.isAdmin === true`: (1) כפתור `📊 אנליטיקה` בתוך סרגל הכלים `#admin-bonus-sync-panel` (`app.js:3026`), ו-(2) קישור מהיר בתוך `#auth-admin-sync-mini` (`app.js:2906`). הכתובת הישירה `GET /admin/analytics` נאכפת בצד השרת באמצעות `require_admin()`.
- ‏**מחלקות CSS**: `.admin-analytics-shell`, `.atc-topbar`, `.atc-kpi-strip`, `.atc-gate-pipeline`, `.atc-gate-node`, `.atc-gate-dropoff`, `.atc-chart-panel`, `.atc-mode-bar`, `.atc-zero-table`.

#### ‏תרשים שלד (Wireframe) דסקטופ RTL (`>=1180px`, `max-width: 1440px`, `dir="rtl"`)

```text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ [← חזרה למתכנן]  🛡️ מרכז בקרה · אנליטיקה פרטית    [היום|7 ימים|30 ימים*|90 ימים] [CSV] │
│  🔒 צד-ראשון ב-SQLite · ללא סקריפטים חיצוניים · ללא שמירת IP · owner@gmail.com          │
├────────────────────────────────────────────────────────────────────────────────────────┤
│  [ביקורים ייחודיים]   [סה״כ חיפושים]     [אורחים / מחוברים]    [שיעור אפס מושבי בונוס] │
│       1,284               3,940             64% / 36%               19.6%              │
│     ימי-מבקר (30 יום)   3.1 חיפושים/מבקר   2,522 / 1,418        772 חיפושים ללא בונוס   │
├────────────────────────────────────────────────────────────────────────────────────────┤
│  ★ משפך המרה — 5 תחנות יציאה (RTL מימין לשמאל · קוהורט יומי מדורג + סה״כ גולמי)         │
│  ┌──────────┐  78%   ┌──────────┐  59%   ┌────────────┐  37%   ┌──────────┐  62%   ┌──────────┐│
│  │ 1. ביקור │ ◄───── │ 2. חיפוש │ ◄───── │ 3. פתיחת   │ ◄───── │ 4. כניסת │ ◄───── │ 5. מעבר  ││
│  │  1,284   │ (-22%) │  1,002   │ (-41%) │    הצעה    │ (-63%) │   Gmail  │ (-38%) │  לאל על  ││
│  │  100%    │        │          │        │    591     │        │   219    │        │   136    ││
│  └──────────┘        └──────────┘        └────────────┘        └──────────┘        └──────────┘│
├────────────────────────────────────────────────────────┬───────────────────────────────┤
│  חיפושים יומיים — אורחים מול משתמשים מחוברים           │  פילוח מצב חברות תעופה        │
│  [Inline SVG Stacked Bar Chart · 30 bars]              │  [████████████████████] 100%  │
│  ■ אורחים (#7CE3E6)  ■ מחוברים (#F5B841)               │  EL_AL_ONLY:  3,940 (100.0%)  │
│  Hover/focus tooltip: תאריך · אורחים · מחוברים · 0-בונוס│  ALL_AIRLINES:    0   (0.0%)  │
│                                                        │  ⓘ ממשק האתר ממוקד ב-EL AL   │
├──────────────────────────────┬─────────────────────────┴───────────────────────────────┤
│  חגים מבוקשים (Top 8)        │  יעדים מבוקשים (Top 10 · ללא ANYWHERE, מוצג בנפרד)      │
│  פסח 2027    ████████ 1,120  │  ROM רומא    ██████████ 842  (21.4% · 52% ללא בונוס)    │
│  סוכות 2027  ██████   784    │  ATH אתונה   ████████   691  (17.5% · 41% ללא בונוס)    │
│  חנוכה 2026  █████    612    │  BKK בנגקוק  ██████     510  (12.9% · 68% ללא בונוס)    │
│  תאריכים...  ████     490    │  LON לונדון  █████      422  (10.7% · 33% ללא בונוס)    │
│                              │  ── "כל היעדים (ANYWHERE)": 31.2% מכלל החיפושים ──       │
├──────────────────────────────┴─────────────────────────────────────────────────────────┤
│  ⚠️ חיפושים ללא תוצאות / אפס מושבי בונוס (לתעדוף משיכת נתונים · מיון לפי תדירות)       │
│  יעד       | חג / חודש        | מצב לוח   | ממוצע נוסעים | חיפושים ריקים | אחרון        │
│  ROM רומא  | פסח 2027 (04)    | משרד חינוך| 3.8          | 118           | 28/11 18:40 │
│  TYO טוקיו | סוכות 2027 (10)  | משק       | 2.2          | 74            | 28/11 17:12 │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

#### ‏תרשים שלד (Wireframe) מובייל RTL (`<768px`)

```text
┌──────────────────────────────────┐
│ [← מתכנן]  🛡️ אנליטיקה פרטית [↻] │
│ [היום] [7י׳] [30י׳*] [90י׳]      │
├─────────────────┬────────────────┤
│ ביקורים ייחודיים│ סה״כ חיפושים   │
│      1,284      │     3,940      │
├─────────────────┼────────────────┤
│ אורחים / מחוברים│ אפס מושבי בונוס│
│    64% / 36%    │     19.6%      │
├─────────────────┴────────────────┤
│ ★ משפך המרה (מסלול אנכי)         │
│  [1. ביקור          1,284 · 100%]│
│         ↓ 78% (-22%)             │
│  [2. חיפוש          1,002 ·  78%]│
│         ↓ 59% (-41%)             │
│  [3. פתיחת הצעה       591 ·  46%]│
│         ↓ 37% (-63%)             │
│  [4. כניסת Gmail      219 ·  17%]│
│         ↓ 62% (-38%)             │
│  [5. מעבר לאל על      136 ·  11%]│
├──────────────────────────────────┤
│ חיפושים יומיים (14 ימים · גלילה) │
│ [Inline SVG Bars · touch tooltip]│
├──────────────────────────────────┤
│ ⚠️ כרטיסי אפס-תוצאות (ערימה)     │
│ ROM רומא · פסח 2027 · 118 חיפושים│
│ TYO טוקיו · סוכות 2027 · 74      │
└──────────────────────────────────┘
```

#### ‏מצבים אינטראקטיביים (משטח 1)

| מצב | טיפול ויזואלי ומיקרו-קופי עברי בלשון פעילה |
|---|---|
| **טעינה (Loading)** | שלד הבהוב בכחול-צי כהה (`#163661 → #1E4478`) המשמר במדויק את גבהי ה-KPI, המשפך והתרשימים (אפס CLS). |
| **לא מורשה (`401` / `403`)** | כרטיס ממורכז על `--canvas-limestone` (אפס דליפת DOM ניהולי): סמל מנעול + `"אזור ניהול פרטי"` + (לאורח) `"גישה ללוח האנליטיקה זמינה לחשבון ה-Gmail של בעלי האתר בלבד."` + `"התחברות עם Gmail"`; (למשתמש שאינו הבעלים) `"החשבון המחובר אינו מורשה לצפות בנתוני הניהול."` + `"חזרה למתכנן החופשות"`. |
| **ריק (`0` אירועים בטווח)** | כרטיס מובנה: `"אין אירועי שימוש בטווח התאריכים שנבחר."` + `"הרחבה ל-90 ימים"`. |
| **שגיאה (Error)** | רצועה ממוסגרת אלמוג: `"טעינת נתוני האנליטיקה נכשלה."` + `"ניסיון נוסף"`. |
| **סינון צולב (Cross-Filter)** | לחיצה על כל שורה בטבלת אפס-התוצאות מדגישה את אותו יעד/חג לרוחב לוחות היעדים המבוקשים והחגים המבוקשים. |

---

### ‏7.4 משטח 2 — מועדפים, שיתוף לבן/בת זוג, רציפות אורחים והתראות מושבי בונוס

#### ‏נקודות שילוב בניווט ובכרטיסים

- ‏**כותרת כרטיס ההצעה (`.proposal-header-actions`, `app.js:5593-5596`)**: הוספת `.btn-save-favorite` (`♡ שמירה` / במצב שמור `♥ שמור`) ישירות בצמוד אל `📤 שתף` ואל `ⓘ מדריך הזמנה`. במסכים מתחת ל-`<560px`, גלולת אייקון קומפקטית בגודל `30×30px` התואמת לכפתורי הפעולה הקיימים בכרטיס (`app.css:4280`).
- ‏**כותרת עליונה בדסקטופ (`.desktop-zone-nav`, `index.html:21-126`)**: הוספת גלולת `♥ מועדפים והתראות` עם תג מונה פליז חי + גלולת `📊 תובנות וזמינות` לצד `📅 לוח חופשות`.
- ‏**רציף אגודל תחתון במובייל (`#mobile-thumb-dock`, `<1024px`)**: שדרוג מ-4 משבצות ל**רציף אגודל מאוזן בן 5 משבצות** (`grid-template-columns: repeat(5, minmax(0, 1fr))`, אזורי מגע בגובה מינימלי `min-height: 48px`, ברוחב ~72px בטלפוני 360px): `🔍 חיפוש` · `✈️ חלופות` · `♥ שמורים` (עם נקודת חיווי) · `📊 תובנות` · `📅 חופשות`. (הרכב הטסים `הרכב טסים` נותר נגיש מיידית בהקשה אחת מעל החיפוש באמצעות כפתור `עריכה` הקבוע ב-`#household-summary-bar` בשורות `index.html:333-336`.)

#### ‏תרשים שלד (Wireframe) דסקטופ RTL — מגירת התיקייה האחודה (`♥ מועדפים` ומטריצת ההשוואה)

```text
┌────────────────────────────────────────────────────────┐
│  [♥ מועדפים (3)*]   [🎯 צייד בונוס (2)]            [✕] │
├────────────────────────────────────────────────────────┤
│  [⚖️ השוואה (2 נבחרו)]  [🔗 שיתוף לבן/בת זוג]  [✉️ למייל] │
├────────────────────────────────────────────────────────┤
│ ┌────────────────────────────────────────────────────┐ │
│ │ [✓ להשוואה]  🏛️ רומא · TLV ⇄ FCO   [● זמין]  [🗑] │ │
│ │ 2027-04-14 → 2027-04-20 · 6 לילות · בונוס דו-כיווני │ │
│ │ 🎫 החל מ-28,000 נק׳ · 💼 2 ימי חופש · ☀️ 21°C     │ │
│ │ 🏷️ הערה: [מלון קרוב לטרסטוורה? מתאים גם לקטנה  ✎] │ │
│ │ [✈️ להזמנה באל על ↗]       [🎯 התראה על שינוי]    │ │
│ └────────────────────────────────────────────────────┘ │
│ ┌────────────────────────────────────────────────────┐ │
│ │ [✓ להשוואה]  🏖️ אתונה · TLV ⇄ ATH [⚠️ נותר 1] [🗑] │ │
│ │ 2027-04-15 → 2027-04-21 · 6 לילות · בונוס בהלוך   │ │
│ │ 🎫 החל מ-16,000 נק׳ · 💼 2.5 ימי חופש · ☀️ 23°C   │ │
│ │ 🏷️ הערה: [+ הוספת הערה קצרה להשוואה...]           │ │
│ └────────────────────────────────────────────────────┘ │
└────────────────────────────────────────────────────────┘

Expanded Compare Matrix (`min(1180px, 94vw)` on desktop; horizontal snap-scroll 2-col on mobile):
┌────────────────────┬─────────────────────────┬─────────────────────────┐
│ קריטריון השוואה    │ 🏛️ רומא (TLV ⇄ FCO)     │ 🏖️ אתונה (TLV ⇄ ATH)    │
├────────────────────┼─────────────────────────┼─────────────────────────┤
│ תאריכים ולילות     │ 14–20 באפר׳ 2027 (6 ל׳) │ 15–21 באפר׳ 2027 (6 ל׳) │
│ כיסוי מושבי בונוס  │ ★ דו-כיווני (זמין)      │ הלוך בלבד (נותר מושב 1) │
│ נקודות מינ׳ לכרטיס │ 28,000 נק׳              │ ★ 16,000 נק׳            │
│ ימי חופש מהעבודה   │ ★ 2 ימי חופש            │ 2.5 ימי חופש            │
│ מזג אוויר ממוצע    │ 21°C · נעים לטיול       │ ★ 23°C · שמשי           │
│ הערה אישית         │ מלון קרוב לטרסטוורה?    │ —                       │
│ פעולה              │ [✈️ להזמנה באל על ↗]    │ [✈️ להזמנה באל על ↗]    │
└────────────────────┴─────────────────────────┴─────────────────────────┘
```
‏*(תאים מנצחים המסומנים ב-`★` מקבלים רקע `--pine-tint: #E7F7F2` וצבע טקסט `--pine-bridge: #0C7A60`.)*

#### ‏תצוגת שיתוף לבן/בת זוג ללא התחברות (`/share/<token>`)

- ‏נפתחת ישירות בדסקטופ או במובייל **ללא צורך בהתחברות** ו**ללא חשיפת מייל או פרטים אישיים (PII) של הבעלים**.
- ‏מציגה כותרת ממותגת (`breezyflights`), כותרת שיתוף (`"אופציות לפסח 2027"`), הערת פתיחה לבן/בת הזוג ברצועת פתק מזוודה חמימה, מתג מעבר בין **כרטיסי חופשה** לבין **טבלת השוואה**, קישורים ישירים לאל על / Google Flights, וקריאה לפעולה בלתי פולשנית בתחתית העמוד: `"רוצים לבדוק תאריכים או יעדים נוספים? פתחו את מתכנן החופשות"`.

#### ‏גיליון ערך הקשרי — מעבר רציף ללא אובדן מידע מאורח למשתמש מחובר

‏הטקסט המוצג לאורח לפני מעבר ל-Google OAuth (במקום חומת התחברות קשיחה):
- ‏**כותרת (שמירת מועדף)**: שמירת החופשה לרומא (14–20 באפר׳ 2027) בחשבון ה-Gmail שלך
- ‏**כותרת (הפעלת התראת בונוס)**: הפעלת צייד כרטיסי בונוס לרומא ואתונה (פסח 2027 · 4 מושבים)
- ‏**הבטחת רציפות**: כל נתוני החיפוש, הרכב הנוסעים וההצעה שבחרת יישמרו אוטומטית וימתינו לך מיד עם החזרה.
- ‏**כפתור ראשי**: המשך עם Gmail לשמירה
- ‏**טוסט אישור עם החזרה**: התחברת בהצלחה — החופשה לרומא נשמרה למועדפים (או: התחברת בהצלחה — התראת בונוס הופעלה לכתובת `user@gmail.com`)

#### ‏כרטיס רדאר 0 מושבי בונוס (בתוך `.awaiting-flights-scrim`, `app.js:5152`) ולשונית `🎯 צייד בונוס`

```text
Inside .awaiting-flights-scrim (when zero_bonus_alert_suggestion.should_prompt === true):
┌─────────────────────────────────────────────────────────────────────────┐
│ 🎯 צייד כרטיסי בונוס — קבלו מייל ברגע שמושבים ייפתחו                    │
│ מעקב אוטומטי עבור: רומא (ROM), אתונה (ATH) · פסח 2027 · 4 מושבים        │
│ [מחלקה: תיירים ▾]  [מושבים: 4 ▾]  [☑ שילוב מחלקות]                      │
│ [☑ אישור קבלת התראות למייל המאומת user@gmail.com]   [🔔 הפעלת התראה]    │
│ ⓘ מאגר אל על מדווח עד 2+ מושבים — נתריע כשייפתחו 2+ לאימות מהיר בצ׳ק-אאוט│
└─────────────────────────────────────────────────────────────────────────┘

Inside Dossier Drawer -> [🎯 צייד בונוס (2)] Tab:
┌────────────────────────────────────────────────────────┐
│ ● התראות מייל פעילות אל user@gmail.com        [כיבוי]  │
│   (מסונכרן דו-כיוונית עם #input-notifications-opt-in)  │
├────────────────────────────────────────────────────────┤
│ [+ יצירת התראת בונוס חדשה]                             │
├────────────────────────────────────────────────────────┤
│ ┌────────────────────────────────────────────────────┐ │
│ │ ● פעיל · נבדק היום 08:15           [השהה]  [מחק]   │ │
│ │ רומא (ROM), אתונה (ATH) · פסח 2027                 │ │
│ │ 4 מושבים · תיירים (+שילוב מחלקות) · דו-כיווני      │ │
│ └────────────────────────────────────────────────────┘ │
│ ┌────────────────────────────────────────────────────┐ │
│ │ ✨ נמצאו מושבים! נשלח מייל ב-28/11                 │ │
│ │ וינה (VIE) · חנוכה 2026 · 2 מושבים                 │ │
│ │ [✈️ צפייה בטיסות עכשיו]          [המשך לעקוב]      │ │
│ └────────────────────────────────────────────────────┘ │
└────────────────────────────────────────────────────────┘
```

#### ‏תבניות מייל HTML ב-RTL (`EmailTransport` מבוסס ספרייה תקנית בלבד, CSS מוטמע בטוח לטבלאות)

‏כל המיילים היוצאים משתמשים ב-`<html dir="rtl" lang="he">` (או `dir="ltr" lang="en"` בהתאם להעדפת `preferred_locale` של המשתמש), פריסת טבלה ממורכזת ברוחב מרבי `600px`, סגנונות מוטמעים inline (תואמי Gmail ו-Apple Mail), כותרת עליונה בסגנון סיפון טיסה (`#0B1F3A`), תגיות `dir="ltr"` סביב קודי IATA, תאריכים ומספרי טיסות, כותרות `List-Unsubscribe` לפי RFC 8058, והערת אי-שיוך מחייבת לאל על בתחתית המייל.

‏**1. תבנית מייל התראת מושבי בונוס (`Bonus-Seat Alert Email`)**:
- ‏**שורת נושא**: 🎯 נפתחו מושבי בונוס לרומא (פסח 2027) — 4 מושבים במעקב
- ‏**גוף המייל**: באנר עליון כהה של breezyflights, כרטיס טיסה מנוקד עם מספרי טיסות (`LY385` הלוך / `LY386` חזור), תאריכים בפורמט `dir="ltr"`, סטטוס מושבים (`2+ מושבים בתיירים — מומלץ לאמת 4 מושבים בצ׳ק-אאוט של אל על`), נקודות מתמיד מינימליות לכרטיס, כפתור ראשי יחיד **"בדיקה והזמנה באתר"**, ושורת סיום עם קישורי **"ניהול התראות"** ו-**"הסרה בלחיצה אחת מהתראה זו"** (ללא צורך בהתחברות).

‏**2. תבנית מייל סיכום מועדפים (`Shortlist Summary Email`)**:
- ‏**שורת נושא**: ✈️ רשימת החופשות השמורות שלך — 3 הצעות להשוואה
- ‏**גוף המייל**: הערת פתיחה אישית (אם הוזנה), כרטיסי סיכום מסודרים לכל חופשה שמורה כולל תאריכים, לילות, נקודות מינימליות, ימי חופש מהעבודה, מזג אוויר, והערת המזוודה האישית ברקע חם (`#FEF5E7`), כפתור **"פתיחת טבלת ההשוואה המלאה"** (מקושר ל-`/share/<token>` אם נבחר), והבהרת אי-שיוך לאל על.

#### ‏מצבים אינטראקטיביים (משטח 2)

| מצב | טיפול ויזואלי ומיקרו-קופי עברי בלשון פעילה |
|---|---|
| **רשימת מועדפים ריקה (`♥ מועדפים (0)`)** | קו מתאר מנוקד של כרטיס עלייה למטוס על `--canvas-limestone`: `"עדיין לא שמרת חופשות להשוואה."` + `"לחצו על ♡ שמירה בכל הצעת חופשה כדי לשמור, להוסיף הערה ולהשוות מול בן/בת הזוג."` + `"חזרה לתוצאות החיפוש"`. |
| **ללא התראות פעילות (`🎯 צייד בונוס (0)`)** | כרטיס רדאר ריק ממוסגר ענבר (`--brass-tint` / `--brass-border`): `"אין כרגע התראות בונוס פעילות."` + `"הגדירו יעד וחג ונתריע במייל ברגע שייפתחו מושבי בונוס."` + `"+ יצירת התראת בונוס ראשונה"`. |
| **קישור שיתוף שפג תוקפו או בוטל (`404` ב-`/share/<token>`)** | כרטיס עלייה למטוס ממורכז על `--canvas-limestone` (אפס PII של הבעלים, ללא הצגת הטוקן): `"קישור השיתוף פג תוקף או בוטל"` + `"הקישור אינו זמין עוד. ניתן לבקש קישור מעודכן או לתכנן חופשה חדשה ישירות באתר."` + `"פתיחת מתכנן החופשות"`. |
| **חסר אישור קבלת מיילים (`409 notifications_opt_in_required`)** | הדגשה ענברית מוטמעת ומיקוד אוטומטי על תיבת האישור בתוך חלונית ההתראה / כרטיס הרדאר: `"נדרש אישור מפורש לקבלת התראות למייל המאומת לפני הפעלת צייד הבונוס."` |
| **טעינה ושגיאה בבדיקת זמינות חיה (`?recheck=1`)** | במהלך הבדיקה החוזרת, תצלומי המצב השמורים מרונדרים מיידית (אפס CLS) עם גלולת פעימה עדינה `"בודק זמינות עדכנית..."`; במקרה של שגיאת רשת/בדיקה, תצלומי המצב השמורים נותרים ללא פגע לצד תג מעומעם `"לא ניתן לאמת זמינות כרגע"` + `"ניסיון חוזר"`. |

---

### ‏7.5 משטח 3 — תצוגת תובנות נתונים למשתמש ("תובנות וזמינות")

#### ‏תרשים שלד (Wireframe) דסקטופ RTL (`/insights`, `>=1180px`, `dir="rtl"`)

```text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│  📊 תובנות ביקוש וזמינות מושבי בונוס           [כל היעדים* | אירופה | ארה״ב והמזרח]    │
│  מבט מעשי על חודשי העומס והיעדים שבהם כרטיסי הבונוס נגמרים מהר — לתזמון חופשה חכם.    │
│  ⓘ עודכן היום 08:15 · מבוסס על מלאי אל על (12 חודשים) + נתוני חיפושים אנונימיים        │
├────────────────────────────────────────────────────────────────────────────────────────┤
│  ★ מפת עומס וזמינות שנתית — 12 חודשים קרובים (RTL מימין לשמאל, צמוד לחגים)             │
│  מקרא:  ■ ביקוש חיפושים (#1452A6)   ■ זמינות 2+ מושבים (#0C7A60)   ✦ חופשת חג          │
│  ┌──────┬──────┬──────┬──────┬──────┬──────┬──────┬──────┬──────┬──────┬──────┬──────┐ │
│  │דצמ׳26│ינו׳27│פבר׳27│מרץ27 │אפר׳27│מאי27 │יונ׳27│יול׳27│אוג׳27│ספט׳27│אוק׳27│נוב׳27│ │
│  │✦חנוכה│      │      │✦פורים│ ✦פסח │✦עצמ׳ │✦שבוע׳│✦גדול │✦גדול │✦ר״ה  │✦סוכות│      │ │
│  │ ████ │ ██   │ ██   │ ███  │██████│ ███  │ ████ │█████ │██████│█████ │██████│ ██   │ │
│  │ ▓▓   │ ▓▓▓▓ │ ▓▓▓▓▓│ ▓▓▓  │ ▓ !! │ ▓▓▓▓ │ ▓▓▓  │ ▓▓   │ ▓ !! │ ▓▓   │ ▓ !! │ ▓▓▓▓▓│ │
│  │ עומס │ רגוע │חלון★│בינוני│שיא🔥 │חלון★│ עומס │ עומס │שיא🔥 │ עומס │שיא🔥 │חלון★│ │
│  └──────┴──────┴──────┴──────┴──────┴──────┴──────┴──────┴──────┴──────┴──────┴──────┘ │
│  [לחיצה על חודש מסננת את היעדים למטה ומציגה כפתור "חיפוש חופשה בחודש זה"]              │
├───────────────────────────────────────────┬────────────────────────────────────────────┤
│  🔥 איפה כרטיסי הבונוס נגמרים הכי מהר?     │  💎 חלונות הזדמנות (זמינות גבוהה / עומס)   │
│  מדד לחץ (0–100): קצב אזילה + ביקוש שיא    │  יעדים וחודשים עם סיכוי גבוה ל-2+ מושבים  │
│                                           │                                            │
│  1. 🏛️ רומא (ROM)     [██████████░]  88   │  • 🏛️ אתונה (ATH) · מאי 2027               │
│     פסח 2027 · זמינות נמוכה וביקוש שיא    │    זמינות גבוהה · החל מ-16,000 נק׳         │
│     [🎯 הפעלת התראת בונוס לרומא]          │    [חפש עכשיו ◂]                           │
│  2. 🌴 בנגקוק (BKK)   [█████████░░]  81   │  • 🎻 וינה (VIE) · פברואר 2027             │
│     סוכות 2027 · ירידה חדה במלאי החודש    │    זמינות גבוהה · החל מ-22,000 נק׳         │
│     [🎯 הפעלת התראת בונוס לבנגקוק]        │    [חפש עכשיו ◂]                           │
│  3. 🗽 ניו יורק (NYC) [████████░░░]  76   │  • ☀️ לרנקה (LCA) · יוני 2027              │
│     אוגוסט 2027 · מעט טיסות עם 2+ מושבים  │    זמינות גבוהה · החל מ-12,000 נק׳         │
│     [🎯 הפעלת התראת בונוס לניו יורק]      │    [חפש עכשיו ◂]                           │
└───────────────────────────────────────────┴────────────────────────────────────────────┘
```

#### ‏תרשים שלד (Wireframe) מובייל RTL (`<768px`)

```text
┌──────────────────────────────────┐
│ 📊 תובנות ביקוש וזמינות          │
│ [כל היעדים*] [אירופה] [רחוקים]   │
├──────────────────────────────────┤
│ ★ מפת 12 חודשים (גלילה אופקית)   │
│ ┌──────────┐ ┌──────────┐ ┌────┐ │
│ │ אפר׳ 27  │ │ מאי 27   │ │ יונ│ │
│ │ ✦ פסח    │ │ ✦ עצמאות │ │ ✦  │ │
│ │ שיא 🔥   │ │ חלון ★   │ │עומס│ │
│ └──────────┘ └──────────┘ └────┘ │
├──────────────────────────────────┤
│ 🔥 נגמרים הכי מהר                │
│ 1. ROM רומא · פסח 2027 · מדד 88  │
│    [🎯 הפעלת התראת בונוס]        │
│ 2. BKK בנגקוק · סוכות · מדד 81   │
│    [🎯 הפעלת התראת בונוס]        │
├──────────────────────────────────┤
│ 💎 חלונות הזדמנות                │
│ • ATH אתונה · מאי 27 [חפש עכשיו] │
│ • VIE וינה · פבר׳ 27 [חפש עכשיו] │
└──────────────────────────────────┘
```

#### ‏מיקרו-אות משולב בחיפוש ומיקרו-קופי למצב התחלה (Cold-Start) בעברית

‏הטקסטים הפעילים המוצגים למשתמש בחיפוש ובמסך התובנות:
- ‏**אות מיקרו משולב בטופס החיפוש (מוצג רק כשקיים אות מובהק)**: 🔥 פסח 2027 הוא חודש שיא ביקוש — מושבי בונוס לרומא (`ROM`) אוזלים מהר מהממוצע · [לכל התובנות ◂]
- ‏**באנר שקיפות במצב התחלה (`LIVE_INVENTORY_ONLY`, פחות מ-50 חיפושים או 10 מבקרים ייחודיים)**: ℹ️ האתר צובר כעת נתוני חיפושים ראשונים — המפה מציגה זמינות חיה ממאגר כרטיסי הבונוס של אל על (12 חודשים קדימה) ולוח חופשות משרד החינוך, ותשלב מגמות ביקוש אנונימיות אוטומטית ככל שיצטברו חיפושים.
- ‏**מצב שגיאה**: טעינת התובנות נכשלה כרגע. ניתן להמשיך לחפש כרגיל או לנסות לטעון שוב.

#### ‏מצבים אינטראקטיביים (משטח 3)

| מצב | טיפול ויזואלי ומיקרו-קופי עברי בלשון פעילה |
|---|---|
| **שלד טעינה (Loading Skeleton)** | הבהוב נקי של `--surface-boarding` / `--surface-recessed` המשמר בדיוק את הגבהים של מטריצת 12 העמודות, טבלת המובילים וחלונות ההזדמנות (אפס CLS). |
| **מצב התחלה (`LIVE_INVENTORY_ONLY`)** | באנר גילוי נאות רגוע בצבע `--azure-tint` מעל המטריצה, המציג מלאי אל על חי ל-12 חודשים + צפיפות חופשות משרד החינוך עד שיצטברו `>= 50` חיפושים על פני `>= 10` מבקרים יומיים ייחודיים. |
| **מצב משולב (`BLENDED_DEMAND_AND_INVENTORY`)** | מטריצה דו-סדרתית (ביקוש ב-Azure + זמינות `2+` ב-Pine) עם סינון צולב אינטראקטיבי בלחיצה על חודש לטבלת המובילים ולחלונות ההזדמנות, ולולאות בלחיצה אחת `"חפש עכשיו"` / `"🎯 הפעלת התראה"`. |
| **שגיאה (Error)** | רצועה ממוסגרת אלמוג (`--danger-ink`): `"טעינת התובנות נכשלה כרגע. ניתן להמשיך לחפש כרגיל או לנסות לטעון שוב."` + `"ניסיון נוסף"`. |

### ‏7.6 כללי הנדסה עבור Hebrew RTL ו-BiDi (רשימת בקרה מחייבת למימוש)

1. ‏**כיווניות המסמך**: שורש `<html dir="rtl" lang="he">` (עובר ל-`dir="ltr" lang="en"` באמצעות `#btn-toggle-locale` / `applyLocaleStrings()` הקיימים).
2. ‏**מאפייני CSS לוגיים בלבד**: כל כלל פריסה חדש בקובץ `frontend/src/styles/app.css` משתמש במאפיינים לוגיים (`margin-inline-start`, `margin-inline-end`, `padding-inline-start`, `border-inline-start`, `inset-inline-end`, `text-align: start`) — אפס מיקום קשיח של `left`/`right` ששובר החלפה ל-EN/LTR.
3. ‏**בידוד BiDi על אסימוני טלמטריה**: עטיפת כל קוד IATA (`TLV ⇄ FCO`), מספר טיסה (`LY385`), תאריך ISO (`2027-04-14`), יחס מספרי (`64% / 36%`), אחוז (`-22%`) וכתובת מייל (`owner@gmail.com`) בתוך `<span class="num" dir="ltr">...</span>` עם `unicode-bidi: isolate;` ב-CSS, כך שסימני מינוס, חצים ונקודתיים לעולם לא יתהפכו בתוך טקסט RTL.
4. ‏**עקביות זרימה כיוונית**:
   - ‏משפך ההמרה בן 5 השערים זורם **מימין לשמאל** (`1. ביקור` ב-inline-start/ימין ← `5. מעבר לאל על` ב-inline-end/שמאל) בעברית RTL ומתהפך באופן נקי באנגלית LTR.
   - ‏מטריצת 12 החודשים זורמת כרונולוגית מ-inline-start (ימין) אל inline-end (שמאל) ב-RTL, בהתאמה לרכיבי אופק 12 החודשים הקיימים בניהול (`.admin-horizon-spark` ב-`app.css:3964`; רשת 12 העמודות `.admin-periods-grid` ב-`app.css:6153`).
   - ‏מגירת התיקייה (Dossier Drawer) נכנסת בגלישה מכיוון `inset-inline-end` (קצה שמאלי ב-RTL, קצה ימני ב-LTR) עם אזורי מגע בגובה מינימלי `min-height: 44px` במובייל (`<768px`).
5. ‏**היגיינת Markdown ב-RTL**: כל בלוק טקסט עברי עצמאי למשתמש או מדריך תיעוד (בדומה אל `SYNC_COMMANDS_GUIDE.md`) פותח כל פסקה, כותרת ופריט רשימה בעברית בסימן `U+200F` (`‏`), ולעולם אינו פותח משפט עברי בתווים לטיניים חשופים.

---

## ‏8. מפת דרכים מדורגת למימוש, אימות ופריסה לייצור

### ‏8.1 פירוט אבני הדרך (M6a – M6d)

| שלב | היקף | קבצים מדויקים ליצירה / עריכה (במהלך המימוש) |
|---|---|---|
| **M6a: ליבת סכמה, תחבורה ופרטיות** | הוספת 7 טבלאות SQLite + 16 אינדקסים; הוספת `do_PATCH`, העברת `remote_addr` ומגבלת `MAX_BODY_BYTES` (`main.py:347`); הוספת נתיבי HTML (`/admin/analytics`, `/insights`, `/share/<token>`); הרחבת `is_private` (`main.py:305-310`) אל `/api/v1/share-links` ו-`/api/v1/analytics`; הוספת `AnalyticsService` (מלח יומי + גיבוב מבקר HMAC + סינון בוטים + beacon מבוסס רשימת היתר); עדכון `sw.js` לגרסה `v4` ועדכון `scrubBrowserClientState()` (`app.js:5987`) לניקוי `/admin/` ו-`/share/`. | `backend/app/storage_cache/schema.sql`, `backend/app/db/schema.sql`, `backend/app/storage_cache/repository.py`, `backend/app/main.py`, `backend/app/analytics_service.py` *(חדש)*, `backend/app/api/v1/endpoints.py`, `frontend/public/sw.js`, `frontend/src/app.js`, וכן עדכון `tables_count == 11 -> 18` ב-4 קובצי הבדיקות (`tests/e2e/test_tier1_features.py`, `tests/e2e/test_tier4_scenarios.py`, `tests/test_m1_calendar_and_maximizer.py`, `tests/test_m3_auth_and_user_isolation.py`). |
| **M6b: לוח אנליטיקת ניהול פרטי (R2)** | מימוש 4 נקודות קצה לאנליטיקת ניהול לבעל האתר בלבד + ייצוא CSV + הוק `gmail_signin` ב-`auth_service.py` + הוקי `sendBeacon` בצד הלקוח + ממשק `/admin/analytics` בסגנון ATC Night-Deck. | `backend/app/auth_service.py`, `backend/app/api/v1/endpoints.py`, `frontend/index.html`, `frontend/src/app.js`, `frontend/src/styles/app.css`, `tests/test_m6_analytics_and_admin.py` *(חדש)*. |
| **M6c: מועדפים, שיתוף לבן/בת זוג, רציפות אורחים והתראות מושבי בונוס (R3)** | חילוץ `EmailTransport` מתוך `share_email_service.py`; מימוש CRUD למועדפים, בדיקת זמינות חיה מחדש, נתיב `/share/<token>` הניתן לביטול, מייל סיכום רב-הצעות, מעבר רציף ללא אובדן מידע `fvp_pending_oauth_intent_v2`, מימוש CRUD עבור `saved_alerts` (אכלוס `expanded_airport_iatas_json` באמצעות `METRO_IATA_EXPANSION`), `zero_bonus_alert_suggestion`, `AlertEvaluatorWorker`, פקודת CLI של `plan-vacation check-alerts`, הסרה מהתראות ב-`GET` לקריאה בלבד + `POST` מיידי לפי RFC 8058, וממשק מגירת התיקייה / כרטיס הרדאר. | `backend/app/share_email_service.py`, `backend/app/alert_service.py` *(חדש)*, `backend/app/api/v1/endpoints.py`, `backend/app/cli/main.py`, `frontend/index.html`, `frontend/src/app.js`, `frontend/src/styles/app.css`, `tests/test_m6_shortlist_and_alerts.py` *(חדש)*. |
| **M6d: תובנות נתונים למשתמש וטיימרים בייצור (R4 ופריסה)** | חיבור עדכוני `bonus_inventory_snapshots` אל תוך `reconcile_live_bonus_slices()` + פקודות `plan-vacation rollup-insights` ו-`prune-salts`; מימוש `/api/v1/insights/overview` ו-`/route-signal` עם `k >= 10` ונסיגת מצב התחלה; בניית תצוגת `/insights` + אותות מיקרו משולבים בחיפוש; התקנת טיימרי `systemd` על `family-vacation-planner-vm`. | `backend/app/storage_cache/repository.py`, `backend/app/insights_service.py` *(חדש)*, `backend/app/api/v1/endpoints.py`, `backend/app/cli/main.py`, `frontend/index.html`, `frontend/src/app.js`, `frontend/src/styles/app.css`, `tests/test_m6_insights.py` *(חדש)*. |

### ‏8.2 יחידות טיימר `systemd` במכונת GCE VM (אפס תלויות חיצוניות נוספות)

‏במכונה `family-vacation-planner-vm`, יש להתקין שתי יחידות oneshot קלות משקל התואמות מילה במילה אל `family-vacation-planner.service` בקובץ `deploy_argolis_gcp.sh:115-137` (אותו משתמש שירות, משתנה מפורש `VACATION_PLANNER_DB_PATH`, וקובץ סביבה אופציונלי `EnvironmentFile=-`):

```ini
# /etc/systemd/system/family-vacation-planner-alerts.service
[Unit]
Description=BreezyFlights Bonus-Seat Alert Safety Sweep & Salt Prune
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=/opt/family_vacation_planner
Environment=VACATION_PLANNER_DB_PATH=/opt/family_vacation_planner/data/vacation_planner.db
EnvironmentFile=-/etc/family_vacation_planner/auth.env
ExecStart=/usr/bin/python3 -m backend.app.cli.main check-alerts --prune-salts

# /etc/systemd/system/family-vacation-planner-alerts.timer
[Unit]
Description=Run BreezyFlights bonus-seat alert sweep every 30 minutes

[Timer]
OnCalendar=*:0/30
Persistent=true
RandomizedDelaySec=20

[Install]
WantedBy=timers.target
```

```ini
# /etc/systemd/system/family-vacation-planner-maintenance.service
[Unit]
Description=BreezyFlights Daily Bonus Inventory Snapshot Rollup & Maintenance
After=network-online.target

[Service]
Type=oneshot
WorkingDirectory=/opt/family_vacation_planner
Environment=VACATION_PLANNER_DB_PATH=/opt/family_vacation_planner/data/vacation_planner.db
EnvironmentFile=-/etc/family_vacation_planner/auth.env
ExecStart=/usr/bin/python3 -m backend.app.cli.main rollup-insights

# /etc/systemd/system/family-vacation-planner-maintenance.timer
[Unit]
Description=Run daily BreezyFlights bonus inventory snapshot rollup at 03:15 UTC

[Timer]
OnCalendar=*-*-* 03:15:00 UTC
Persistent=true
RandomizedDelaySec=20

[Install]
WantedBy=timers.target
```

‏*(הערה תפעולית: שני שירותי הטיימר משמיטים את ההגדרה `User=` כדי להתאים למשתמש הפעיל של `family-vacation-planner.service` בקובץ `deploy_argolis_gcp.sh:115-137` המחזיק בבעלות על `/opt/family_vacation_planner/data/vacation_planner.db` + `-wal`/`-shm` ועל `chmod 700 /etc/family_vacation_planner`; מעבר עתידי למשתמש שירות ייעודי שאינו root יצריך `chown -R` מתואם על פני `/opt/family_vacation_planner/data` ו-`/etc/family_vacation_planner` וכן עדכון של `User=` בכל שלוש היחידות יחד.)*

### ‏8.3 רשימת בקרה לאימות אבטחה, פרטיות וקבלה

‏לפני הכרזה על אבן הדרך `M6` כמוכנה לייצור לאחר המימוש:

1. ‏**שלמות סכמה ומחיקה מדורגת (Cascade)**:
   - ‏בדיקת `PRAGMA foreign_key_check` מחזירה `0` הפרות על פני כל 18 הטבלאות; פקודת `diff -u backend/app/storage_cache/schema.sql backend/app/db/schema.sql` מחזירה פלט ריק.
   - ‏קריאת `DELETE /api/v1/auth/account` מפעילה מחיקה מדורגת לטבלאות `saved_proposals`, `proposal_share_links`, `saved_alerts`, `alert_deliveries` תוך איפוס `usage_events.user_id = NULL` (לשימור סיכומי האנליטיקה המצרפיים).
   - ‏פעולת `reconcile_live_bonus_slices()` המאפסת או מוחקת טיסות שאזלו שומרת על כל השורות ב-`saved_proposals` ללא פגע.
2. ‏**פרטיות ובקרת גישה**:
   - ‏אפס כתובות IP גולמיות מופיעות במקום כלשהו ב-`usage_events` או ב-`daily_visitor_salts`; מלחים הישנים מ-48 שעות מנוקים.
   - ‏נתיב `GET /admin/analytics` מחזיר `302` לאורחים, `403` לחשבונות Gmail שאינם של הבעלים, ו-`200` עם `Cache-Control: no-store, private` + `Vary: Cookie` אך ורק ל-Gmail של הבעלים.
   - ‏נקודת הקצה `GET /api/v1/share-links/{token}` מחזירה אפס פרטים מזהים של המשתמש (`email`, `user_id`, יתרות מועדון, נתוני ילדים) ומחזירה `404` מיידית לאחר ביטול או פקיעת תוקף.
   - ‏נקודת הקצה `POST /api/v1/alerts` דוחה עם `409 notifications_opt_in_required` כאשר `notifications_enabled == 0` ו-`enable_notifications` אינו `true` במפורש; נתיב `GET /api/v1/alerts/unsubscribe/{token}` הוא לקריאה בלבד בקפדנות (מרנדר טופס אישור מבלי לשנות מצב ב-DB), בעוד ש-`POST /api/v1/alerts/unsubscribe/{token}` משהה מיידית את ההתראה ללא התחברות.
3. ‏**בדיקות פונקציונליות ורציפות מקצה לקצה**:
   - ‏אורח לוחץ על `♡ שמירה` או `🔔 הפעלת התראה` ← משלים OAuth בדיקה מקומי (`GET /api/v1/auth/test-oauth-authorize`) ← חוזר אל `/?resume_intent=1` ← הן עבור משתמש חדש לראשונה והן עבור משתמש מחובר חוזר, החיפוש המדויק משוחזר והמועדף/התראה נשמרים אוטומטית.
   - ‏סנכרון טיסת `#live` עם `economy_award_seats = 2, economy_seats_is_two_plus = 1` עבור `FCO` בפסח 2027 מפעיל התראה פעילה של `required_seats = 4` (תיבת הדואר היוצא של `SMTP_TEST_MODE=1` מאמתת מייל HTML ב-RTL, הערת אימות `2+` בצ׳ק-אאוט, כותרת `List-Unsubscribe`, ומניעת כפילויות בתקופת צינון בסנכרון חוזר).
   - ‏נקודת הקצה `GET /api/v1/insights/overview` מחזירה `data_basis = "LIVE_INVENTORY_ONLY"` כאשר `usage_events` ריקה, ועוברת אוטומטית אל `"BLENDED_DEMAND_AND_INVENTORY"` ברגע שקיימים `>= 50` חיפושים על פני `>= 10` מבקרים יומיים ייחודיים, תוך הסתרת כל מקבץ (bucket) עם פחות מ-`< 10` מבקרים ייחודיים.
4. ‏**בדיקות QA ל-Frontend ב-RTL ורספונסיביות**:
   - ‏אימות רוחבי תצוגה של `360px` במובייל ו-`1440px` בדסקטופ הן ב-`dir="rtl" lang="he"` והן ב-`dir="ltr" lang="en"` עבור `/admin/analytics`, מגירת התיקייה (`Shortlist` + `Compare Matrix` + `צייד בונוס`), `/share/<token>`, ו-`/insights` — תוך וידוא אפס גלישה אופקית, אזורי מגע במובייל בגודל `>= 44px`, אסימוני טלמטריה מבודדים ב-`dir="ltr"`, ומעקף של `sw.js` לנתיבים `/admin/` ו-`/share/`.
