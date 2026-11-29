# ‏אפיון מוצר, חוויית משתמש וארכיטקטורת מימוש: צייד הבונוסים (`Bonus-Seat Hunter`)

‏**סטטוס המסמך**: אפיון מוצר, UX וחוזי מימוש מחייבים (אבן דרך `M2` — בסיס ישיר עבור `M4`, `M5` ו-`M6`)  
‏**אפליקציית היעד**: `family_vacation_planner` (`breezyflights.com`)  
‏**מסמכים נלווים**: `PROJECT.md`, `docs/01_architecture_and_tech_stack.md` – `docs/07_analytics_shortlist_alerts_and_insights_plan.md` (מסמך זה מחליף ומעדכן את סעיפים `5` ו-`7.4` ב-`docs/07` בנושא צייד הבונוסים והמגירה הצרה)  
‏**תקן עיצוב UI/UX**: מתודולוגיית `/frontend-design` ועברית RTL קפדנית (`dir="rtl"`, `lang="he"`)

---

## ‏תוכן עניינים

1. ‏[תקציר ומטרת הפיצ׳ר (`Product Goal & Mental Model`)](#1-תקציר-ומטרת-הפיצר-product-goal--mental-model)
2. ‏[ביקורת המצב הקיים (`As-Is UX & Backend Audit Summary`)](#2-ביקורת-המצב-הקיים-as-is-ux--backend-audit-summary)
3. ‏[זרימות משתמש מקצה לקצה (`End-to-End User Journeys`)](#3-זרימות-משתמש-מקצה-לקצה-end-to-end-user-journeys)
4. ‏[חוזי API ומודל נתונים (`Backend, Schema & Frontend Bridge Contracts`)](#4-חוזי-api-ומודל-נתונים-backend-schema--frontend-bridge-contracts)
5. ‏[מקרי קצה ומדיניות טיפול (`Edge Cases Matrix`)](#5-מקרי-קצה-ומדיניות-טיפול-edge-cases-matrix)
6. ‏[עיצוב ממשק, שפה חזותית ורספונסיביות (`/frontend-design`)](#6-עיצוב-ממשק-שפה-חזותית-ורספונסיביות-frontend-design)
7. ‏[רובריקת הערכת שופט עצמאי (`Agent-as-Judge UI/UX Evaluation Rubric`)](#7-רובריקת-הערכת-שופט-עצמאי-agent-as-judge-uiux-evaluation-rubric)

---

## ‏1. תקציר ומטרת הפיצ׳ר (`Product Goal & Mental Model`)

### ‏1.1 למה צייד הבונוסים קיים ומה הבעיה שהוא פותר

‏מושבי בונוס של מועדון הנוסע המתמיד באל על נפתחים ונעלמים בצורה דינמית לאורך השנה — בעקבות שחרורי מלאי נקודתיים, ביטולים של נוסעים אחרים או עדכונים תקופתיים במחשבון הבונוס של אל על. משפחה ישראלית שמתכננת חופשה לפסח, לסוכות או לחופש הגדול אינה יכולה להריץ חיפוש ידני בכל בוקר כדי לבדוק אם נפתחו פתאום מושבי בונוס לרומא, לאתונה או ללונדון.

‏בנוסף, למלאי הבונוס של אל על יש מאפיין ייחודי שמשתמשים חייבים להבין בכנות מלאה: מחשבון הבונוס של אל על (`rbddataclients`) מדווח זמינות מושבים בדרגות של `0`, `1` או `2+` בלבד (ואינו חושף אם קיימים בפועל 3, 4 או 6 מושבים פנויים). לכן **צייד הבונוסים (`Bonus-Seat Hunter`)** נועד לשמש כ**לוח מעקב אוטומטי ואמין** שמחובר ישירות לסנכרוני המלאי החי של אל על, בודק עבור המשתמש את היעדים והחופשות שמעניינים אותו בכל סנכרון, ומציג לו **בתוך האתר** (ובאופציה גם במייל) כל התאמה חיה ברגע שהיא נפתחת — עם גילוי נאות ומדויק לגבי מגבלת `2+` למשפחות של 3 נוסעים ומעלה.

### ‏1.2 מודל מנטלי ברור: מועדפים (`Favorites`) מול צייד בונוסים (`Bonus-Seat Hunter`)

‏כדי שמשתמש חדש יבין בתוך 5 שניות מהו צייד הבונוסים ובמה הוא שונה משמירה למועדפים, הממשק כולו נשען על הבחנה חדה ועקבית בין שני הכלים:

| ‏היבט | ‏♥ מועדפים (`Favorites`) | ‏🎯 צייד בונוסים (`Bonus-Seat Hunter`) |
|---|---|---|
| ‏**מה שומרים?** | ‏**הצעת טיסה קיימת וספציפית** (תאריך יציאה, תאריך חזרה, מספר טיסה ויעד מדויקים) שמצאתי עכשיו בחיפוש. | ‏**חיפוש פתוח / רשימת מעקב** (1–5 יעדים, חג או טווח תאריכים, מספר מושבים ומחלקה) שעדיין לא סגורה על טיסה אחת. |
| ‏**מתי משתמשים?** | ‏כשכבר יש טיסת בונוס זמינה ואני רוצה לשמור אותה, להשוות בראש, לשתף עם בן/בת הזוג או להזמין מאוחר יותר. | ‏כשאין עדיין מושבים פנויים, כשיש רק כיוון אחד, או כשמחכים שייפתחו מושבים נוספים לחג או ליעד המבוקש. |
| ‏**מה קורה אחרי סנכרון?** | ‏הכרטיס המלא מתעדכן בנתוני אמת (מושבים ונקודות); אם הטיסה אזלה, היא עוברת למדור לא-זמין ללא כפתור הזמנה (ועם כפתור 1-קליק להפעלת צייד). | ‏המערכת סורקת אוטומטית את כל הטיסות החדשות מול הקריטריונים שלך, מציגה התאמות חיות בתיבת ההתאמות באתר, ואם בחרת — שולחת גם מייל. |
| ‏**הפעולה המרכזית** | ‏לעיין בכרטיס המלא, לשתף (`📤 שתף`) ולהזמין ישירות באל על. | ‏לפתוח את ההתאמות החדשות שנמצאו, להזמין או לצפות בחיפוש, ולנהל מעקב פעיל עד שמזמינים. |

### ‏1.3 טקסט פתיחה אפס-הסברים בראש המסך (`Onboarding Copy`)

‏בראש מסך צייד הבונוסים תוצג שורת פתיחה אחת, נקייה ונטולת ז׳רגון טכני (15 מילים בדיוק בעברית טבעית):

> ‏**בחרו יעדים וחופשה — נבדוק בכל סנכרון של אל על ונתריע כאן (ובמייל) כשייפתחו מושבי בונוס.**

‏הטקסט המקביל באנגלית (`EN`):

> **Pick destinations and dates — we check every EL AL sync and alert you here (and optionally by email) when award seats open.**

### ‏1.4 עקרונות המוצר המחייבים

1. ‏**תיבת התאמות חיה בתוך האפליקציה תחילה (`In-App Match Inbox First`)**: ערך צייד הבונוסים אינו תלוי בהגדרת SMTP או באישור מיילים. התאמות חיות מוצגות מיד בתוך כרטיס הציד באתר, עם אפשרות להזמין, לצפות בחיפוש או לשמור למועדפים בלחיצה אחת.
2. ‏**שכבת מייל אופציונלית שאינה חוסמת שימוש**: המשתמש בוחר לכל ציד אם לקבל גם התראת מייל (`notify_email`). מעקב בתוך האתר (`notify_email: false`) עובד מיד ללא חומת `409`, בעוד מייל דורש הסכמה מפורשת בחשבון Gmail מאומת.
3. ‏**שקיפות סנכרון מוחלטת (`Sync Transparency`)**: המשתמש רואה בכל רגע מתי מאגר אל על סונכרן לאחרונה, מתי כל ציד נבדק לאחרונה (גם כשיש 0 התאמות), ויכול ללחוץ `"↻ בדוק עכשיו"` כדי לאמת את הציד מול המלאי החי.
4. ‏**אפס קודי IATA גולמיים בשדות הקלט**: כל בחירת יעד נעשית בעברית מתוך קטלוג 58 היעדים הקיים של האפליקציה עם סינון טקסט חופשי, דגלים/אייקונים וצ׳יפים נוחים.
5. ‏**כנות מלאה במגבלת `2+` ובמלאי שאזל**: ציד עבור 3 נוסעים ומעלה מציג הבהרה גלויה שמחשבון אל על מדווח עד `2+` מושבים; אם טיסה שהתאימה אזלה בסנכרון הבא, ההתאמה מתנקה אוטומטית ולעולם אינה נשארת כהתאמה רפאים.

---

## ‏2. ביקורת המצב הקיים (`As-Is UX & Backend Audit Summary`)

‏הטבלה הבאה מרכזת את כל 18 הליקויים המאומתים בקוד של commit `632d2f7` (צד שרת וצד לקוח) שגורמים לחוויית צייד הבונוסים הנוכחית להיות מבלבלת, חלקית או שבורה, לצד המענה המחייב במסמך זה:

| # | ‏שכבה | ‏ליקוי מאומת ב-`632d2f7` (קובץ ושורה) | ‏השפעה על המשתמש | ‏פתרון מחייב באפיון זה |
|---|---|---|---|---|
| 1 | ‏חוויית משתמש / קופי | ‏כיתוב מטעה `🔔 התראות במייל על מושבי בונוס (בקרוב)` ב-`#auth-notif-label-short` (`frontend/index.html:117`). | ‏המשתמש משוכנע שהתראות בונוס כלל אינן פעילות עדיין. | ‏עדכון הכיתוב לשפה חיה ופעילה תוך שמירת `id="auth-notif-label-short"` (סעיף 3.1). |
| 2 | ‏חוויית משתמש / קלט | ‏טופס יצירה ב-`frontend/src/m6_features.js:791–801` מציג 4 תיבות `<input>` ללא `<label>` עם קודי IATA גולמיים (`"ROM, ATH"`), ספרה `"2"` ותאריכים קשיחים `"2027-04-12"`. | ‏משתמש רגיל אינו יודע קודי IATA בעל-פה, אינו מבין מה אומר המספר `2` ואינו יכול לבחור חג. | ‏בורר יעדים עברי עם צ׳יפים (58 ערים), לשוניות חג/תאריכים, מילוי אוטומטי מהרכב הנוסעים ומחלקות (סעיף 3.2). |
| 3 | ‏ארכיטקטורת UI | ‏צייד הבונוסים קבור כטאב משני במגירה צרה (`500px`, `z-index: 130` ב-`m6_features.css:436`) שמסתירה את `#share-plan-modal` (`z-index: 87`) ואת `#booking-handoff-modal` (`z-index: 85`). | ‏פיצ׳ר חבוי ובלתי גלוי; מודלי הזמנה ושיתוף נפתחים מאחורי המגירה! | ‏מעבר למשטח עבודה רחב `#m6-dedicated-view` (`max-width: 1120px`, זרימת מסמך רגילה `z-index: auto`) + כפתור ניווט ייעודי בדסקטופ (סעיף 3.1, 6.5). |
| 4 | ‏צד שרת — API | ‏המתודה `list_alerts()` (`backend/app/alert_service.py:473–489`) שולפת `matched_flights_json` מ-`alert_deliveries` אך **משמיטה אותו** מתשובת `GET /api/v1/alerts`. | ‏התאמות לעולם אינן מופיעות בתוך האפליקציה; אם אין מייל, הצייד נראה ריק. | ‏פתרון והחזרת `live_matches[]`, `live_matches_count` ו-`has_unseen_matches` בכל קריאה (סעיף 4.3). |
| 5 | ‏צד שרת — סטטוס | ‏הסטטוס `TRIGGERED` קיים ב-`schema.sql:466` אך לעולם אינו מוגדר בקוד (`alert_service.py:463`). | ‏אי אפשר להבחין ויזואלית בין ציד שעדיין מחפש לבין ציד שכבר מצא מושבים. | ‏מעבר אוטומטי ל-`TRIGGERED` כשיש התאמות חיות וחזרה ל-`ACTIVE` כשהן אוזלות (סעיף 3.4, 4.1). |
| 6 | ‏צד שרת — יצירה | ‏המתודה `create_alert()` אינה מריצה הערכה מיידית בעת יצירת הציד (`last_checked_at` נשאר `NULL`). | ‏גם כשכבר קיימים מושבי בונוס פתוחים במאגר, המשתמש מקבל ציד ריק בלי משוב מיידי. | ‏בדיקה חיה מיידית בתוך `POST /api/v1/alerts` ו-`PATCH /api/v1/alerts/<id>` (סעיף 3.2, 4.3). |
| 7 | ‏צד שרת — מעקב | ‏שאילתת `evaluate_alerts()` (`alert_service.py:1144–1194`) משתמשת ב-`INNER JOIN`, ולכן צידים עם 0 טיסות מועמדות אינם מקבלים עדכון `last_checked_at`. | ‏הציד נראה "תקוע" ולא-נבדק לנצח (`last_checked_at = NULL`). | ‏עדכון `last_checked_at = now_iso` לכל ציד `ACTIVE`/`TRIGGERED` שנבדק, גם כאשר נמצאו 0 התאמות (סעיף 3.3, 4.5). |
| 8 | ‏צד שרת — סנכרון | ‏נתיב `POST /api/v1/elal-bonus/sync` (`endpoints.py:2224–2313`) מפעיל הערכה רק כש-`imported_rows` אינו ריק — ומדלג על נתיב `reconcile_slices` הריק (`L2255`) ועל `sync_award_availability` (`L2273`). | ‏טיסות שאזלו בסנכרון אינן מתנקות מצידים קיימים, וסנכרון צד-שרת אינו מתריע כלל. | ‏חיבור הערכה לכל 3 נתיבי הסנכרון + ניקוי התאמות שאזלו + fallback סינכרוני ב-`VacationPlannerTestClient` (סעיף 4.5). |
| 9 | ‏צד שרת — פנטום | ‏כאשר טיסות אוזלות לאחר התאמה קודמת, `last_matched_fingerprint` והסטטוס אינם מתנקים. | ‏המשתמש עלול לראות "נמצאה התאמה" על טיסה שכבר אזלה במציאות. | ‏חישוב מחדש של `live_matches` מול `#live` הפעיל בלבד, איפוס ל-`ACTIVE` וניקוי `last_matched_fingerprint` כש-0 התאמות (סעיף 5 מקרה 3). |
| 10 | ‏חוויית משתמש / אישור מייל | ‏יצירת ציד נחסמת בשגיאת `409 notifications_opt_in_required` אם `users.notifications_enabled == 0` גם למי שרוצה מעקב באתר בלבד. | ‏חיכוך מיותר המונע שימוש מיידי בצייד הבונוסים. | ‏הוספת `notify_email` (`0`/`1`): `notify_email: false` מחזיר `201` מיד; `notify_email: true` שומר על הסכמה מפורשת (סעיף 4.4). |
| 11 | ‏צד שרת — עריכה | ‏הנתיב `PATCH /api/v1/alerts/<id>` (`alert_service.py:707–766`) מאפשר עריכה חלקית בלבד ואינו אוכף את תקרת `_MAX_ACTIVE_ALERTS = 15` בעת חידוש ציד `PAUSED`. | ‏משתמש לא יכול לשנות יעדים/תאריכים/מושבים בלי למחוק; ניתן לעקוף את מכסת 15 הצידים. | ‏עריכה מלאה של כל שדות הציד + אכיפת מכסת 15 (`ACTIVE` + `TRIGGERED`) גם בחידוש + בדיקה מיידית (סעיף 4.3). |
| 12 | ‏חוויית משתמש / מחיקה | ‏כפתור המחיקה ב-`m6_features.js:1011–1021` מוחק ציד בלחיצה אחת ללא כל אישור. | ‏אובדן מיידי ובלתי-הפיך של ציד בלחיצה שגויה במובייל או בדסקטופ. | ‏סרגל אישור מוטמע `.m6-inline-confirm-bar` בתוך הכרטיס (בדומה ל-`#auth-delete-confirm-bar`), ללא `window.confirm()` (סעיף 3.5). |
| 13 | ‏חוויית משתמש / מובייל | ‏ב-`app.css:2901` הסרגל `.mobile-thumb-dock` מוגדר ל-4 עמודות למרות 5–6 כפתורים (גולש ל-2 שורות!), וב-`app.js:8281–8306` חסר `if (!zoneId) return;`. | ‏סרגל הניווט התחתון במובייל נשבר ל-2 שורות ומשבש את מצב האזור הפעיל בלחיצה על שמורים. | ‏תיקון לשורה אחת של 5 עמודות (`repeat(5, minmax(0, 1fr))`), הוספת `if (!zoneId) return;` וסגירה אוטומטית של `#m6-dedicated-view` (סעיף 3.1). |
| 14 | ‏צד לקוח — באג | ‏הפונקציה `applyLocaleStrings()` (`app.js:6710–6720`) כותבת `el.textContent` ישירות על כפתור ניווט שיש עליו `data-he`/`data-en` (`index.html:58`) ומוחקת את ה-`<span class="m6-nav-badge">` שבתוכו. | ‏החלפת שפה ל-`EN` מעלימה לחלוטין את תג ההתראות החדשות מהניווט. | ‏בידוד טקסט התווית בתוך `<span class="desktop-nav-label" data-he="..." data-en="...">` נפרד מתג ה-badge + קריאת `FVP_M6.onLocaleChanged()` (סעיף 3.1). |
| 15 | ‏צד שרת — לוח עברי | ‏הפונקציה `_is_shabbat_flight()` (`alert_service.py:380–401`) מתעלמת לחלוטין מיום כיפור ואינה בודקת שעות נחיתה בשבת. | ‏צייד הבונוסים עלול להתריע על טיסה הממריאה או נוחתת בנתב״ג בעת סגירת יום כיפור. | ‏אכיפה קבועה של `is_tlv_yom_kippur_closure` (תוך התרת שהייה בחו״ל) + סינון המראה/נחיתה בשבת כשמסומן (סעיף 5 מקרה 7). |
| 16 | ‏צד שרת — מטרופולין | ‏התנאי `ib["origin_iata"] != ob["destination_iata"]` (`alert_service.py:1238`) פוסל טיסות הלוך-ושוב בין שני שדות של אותו מטרופולין (`LHR`/`LTN` בלונדון, `JFK`/`EWR` בניו יורק, `MIA`/`FLL` במיאמי). | ‏התאמות לגיטימיות לחופשות בלונדון ובניו יורק נופלות ואינן מדווחות למשתמש. | ‏זיווג מטרופוליני באמצעות `METRO_IATA_EXPANSION` עם שדה `return_origin_iata` ועדיפות דירוג לשדה זהה (סעיף 5 מקרה 8). |
| 17 | ‏צד שרת — נקודות | ‏בדיקת `max_points_per_ticket` (`alert_service.py:321`) משווה את התקרה מול כיוון אחד בלבד במקום מול מחיר ההלוך-ושוב. | ‏טיסה שעולה `25,000 + 25,000 = 50,000` נק׳ עוברת תקרה של `30,000` נק׳ לכרטיס! | ‏השוואה מול סכום הלוך+חזור (`ob_pts + ib_pts`) ב-`BOTH_DIRECTIONS`, ומול כיוון אחד במצבים חד-כיווניים (סעיף 5 מקרה 12). |
| 18 | ‏צד שרת — אבטחה ומייל | ‏הקוד ב-`alert_service.py:1376–1380` מסובב את `unsubscribe_token_sha256` בכל שליחת מייל מחדש. | ‏קישור "הסרה בלחיצה" ממייל שנשלח בשבוע שעבר מחזיר `404` ברגע שנשלח מייל חדש. | ‏גזירת טוקן יציב פר-ציד באמצעות HMAC (`alert_id` + גרסה) ושמירה על `GET` לקריאה בלבד מול `POST` להשהיה (סעיף 5 מקרה 14). |

---

## ‏3. זרימות משתמש מקצה לקצה (`End-to-End User Journeys`)

### ‏3.1 נקודות כניסה וגילוי (`Entry Points & Navigation`)

#### ‏א. ניווט ראשי בדסקטופ (`.desktop-zone-nav`, רוחב `>= 1024px`)

‏לאחר הסרת לוח התובנות (`R1`), סרגל הניווט העליון ב-`frontend/index.html` מציג **3 כפתורים ראשיים ברורים ומאוזנים**, ללא ערבוב של מועדפים וצייד הבונוסים לכפתור אחד:

1. ‏כפתור `#btn-toggle-calendar`: `<span class="desktop-nav-label" data-he="📅 לוח חופשות" data-en="📅 Holiday Calendar">📅 לוח חופשות</span>`
2. ‏כפתור `#btn-open-favorites`: `<span class="desktop-nav-label" data-he="♥ מועדפים" data-en="♥ Favorites">♥ מועדפים</span><span class="m6-nav-badge" id="m6-nav-favorites-badge" hidden>0</span>`
3. ‏כפתור `#btn-open-hunter`: `<span class="desktop-nav-label" data-he="🎯 צייד בונוסים" data-en="🎯 Seat Hunter">🎯 צייד בונוסים</span><span class="m6-nav-badge m6-nav-badge-hunter" id="m6-nav-hunter-badge" hidden>0</span>`

‏**חוקי תצוגה לתג צייד הבונוסים (`#m6-nav-hunter-badge`)**:
- ‏כאשר `total_unseen_matches > 0`: התג מוצג בצבע `--pine-bridge` (`#0C7A60`) עם טקסט לבן והבהוב עדין חד-פעמי (תוך כיבוד `prefers-reduced-motion`), המציג את מספר ההתאמות שטרם נקראו (למשל `1` או `2`).
- ‏כאשר `total_unseen_matches == 0` אך `active_count > 0`: התג מוצג בצבע `--brass-matmid` (`#C67A12`) שקט המציג את מספר הצידים הפעילים.
- ‏כאשר אין צידים פעילים או המשתמש אורח: התג מוסתר (`hidden`).
- ‏**הגנת החלפת שפה**: מאפייני `data-he` ו-`data-en` נמצאים אך ורק על `<span class="desktop-nav-label">` הפנימי (ולעולם לא על `<button>` העוטף את ה-badge), ובסיום `applyLocaleStrings()` ב-`app.js` תתבצע קריאה ל-`window.FVP_M6?.onLocaleChanged?.()`.

#### ‏ב. סרגל ניווט תחתון במובייל וטאבלט (`.mobile-thumb-dock`, רוחב `< 1024px`)

‏הסרגל התחתון מתוקן ל**שורה אחת בלבד של 5 עמודות שוות** (`grid-template-columns: repeat(5, minmax(0, 1fr))`, יעד עיצובי לגובה כולל `<= 64px`, תקרת אימות CDP אוטומטית `<= 68px` כולל גבול ועיגול פיקסלים) תוך שמירה מלאה על המזהים והתוויות המאומתים בטסטי E2E (`[data-dock-zone="zone-profile"]` עם `"הרכב טסים"` ו-`#btn-mobile-dock-calendar` עם `"חופשות"`):

| ‏עמודה | ‏אייקון | ‏תווית עברית (`data-he`) | ‏תווית אנגלית (`data-en`) | ‏מזהה / מאפיין DOM | ‏התנהגות בלחיצה |
|---|---|---|---|---|---|
| 1 | `🔍` | ‏חיפוש | `Search` | `data-dock-zone="zone-search"` | ‏סוגר `#m6-dedicated-view` (אם פתוח) וגולל לאזור החיפוש. |
| 2 | `👥` | ‏הרכב טסים | `Travelers` | `data-dock-zone="zone-profile"` | ‏סוגר `#m6-dedicated-view` ופותח את חלונית הרכב הנוסעים. |
| 3 | `✈️` | ‏חלופות | `Deals` | `data-dock-zone="zone-results"` | ‏סוגר `#m6-dedicated-view` וגולל לתוצאות החיפוש. |
| 4 | `📅` | ‏חופשות | `Calendar` | `#btn-mobile-dock-calendar`, `data-dock-zone="zone-calendar"` | ‏סוגר `#m6-dedicated-view` ופותח את לוח החופשות. |
| 5 | `🎯` / `♥` | ‏שמורים וצייד | `Saved & Hunter` | ‏מזהה `#btn-mobile-dock-dossier` (ללא `data-dock-zone`) | ‏פותח את `#m6-dedicated-view`: אם `total_unseen_matches > 0` עובר אוטומטית לטאב **🎯 צייד בונוסים**; אחרת נפתח בטאב האחרון או **♥ מועדפים**. |

‏**דרישות תיקון JS ו-CSS בסרגל התחתון**:
- ‏בתוך מאזין הלחיצה על `.mobile-dock-btn` ב-`frontend/src/app.js:8281–8306`, יש להוסיף מיד לאחר קריאת `zoneId`: בדיקת `if (!zoneId) return;` כדי שלא לשבש את `state.lastActiveMobileZone`, ולסגור את `#m6-dedicated-view` (`window.FVP_M6?.closeDedicatedWorkspace?.()`) בכל לחיצה על כפתור בעל `data-dock-zone`.
- ‏ה-badge (`#m6-mobile-dossier-badge`) ממוקם אבסולוטית בפינה העליונה (`position: absolute; top: 2px; inset-inline-end: 6px;`) כדי לא להזיז את מירכוז האייקון; ברוחב `<= 420px` גודל תווית הכפתור הוא `0.72rem` עם `white-space: nowrap` כך שכל 5 הכפתורים יושבים בשורה אחת מושלמת ברוחב `390px` (`71.6px` לכפתור).

#### ‏ג. משטח העבודה הייעודי (`#m6-dedicated-view`)

‏במקום מגירה צדדית צרה (`500px`, `z-index: 130`), גם **מועדפים** וגם **צייד בונוסים** נפתחים בתוך משטח העבודה הרחב `#m6-dedicated-view` (`max-width: 1120px`, `z-index: auto` בזרימת המסמך הרגילה מתחת ל-`#app-header`), הכולל בראשו:
- ‏כפתור חזרה ברור: `→ חזרה לחיפוש` (`closeDedicatedWorkspace()`).
- ‏מתג לשוניות בולט (Segmented 2-Tab Switcher): **`♥ מועדפים (N)`** | **`🎯 צייד בונוסים (M · X חדשים)`** (שימושי במיוחד במובייל/טאבלט וגם למעבר מהיר בדסקטופ).
- ‏כפתור פעולה ראשי בטאב צייד הבונוסים: **`+ ציד בונוסים חדש`** (פותח/מקפיץ את טופס היצירה העברי).

#### ‏ד. 3 נקודות כניסה הקשריות בלחיצה אחת (`1-Click Contextual CTAs`)

1. ‏**חיפוש עם 0 תוצאות בונוס (`.awaiting-flights-scrim` משודרג)**:
   - ‏כאשר `POST /api/v1/vacations/search` מחזיר `zero_bonus_alert_suggestion`, מוצג כרטיס רדאר נקי בעברית מלאה עם צ׳יפים של היעדים, החג/התאריכים, מספר המושבים והמחלקה (אפס קודי IATA גולמיים).
   - ‏אם החיפוש היה ספציפי (1–5 יעדים): כפתור ראשי **`🎯 הפעל צייד בונוסים לחיפוש הזה`** יוצר את הציד (או עובר התחברות Gmail רציפה לאורח) וקישור משני **`⚙️ התאמת אפשרויות הציד`** פותח את הטופס המלא ממולא מראש.
   - ‏אם החיפוש היה `ANYWHERE` (`destination_iatas: []`): הממשק **לעולם אינו מחליף בשקט ל-`"ROM"`** אלא מציג בורר עברי מהיר עם צ׳יפים פופולריים (רומא, אתונה, לונדון, פריז, בנגקוק, ניו יורק + חיפוש חופשי) ומאפשר בחירת 1–5 יעדים לפני הפעלת הציד.
2. ‏**חיפוש עם תוצאות קיימות (`#m6-search-hunter-strip`)**:
   - ‏בכל תוצאת חיפוש שיש בה 1+ הצעות, מוצגת רצועה שקטה ומאופקת מתחת לתוצאות (או מתחת ל-`#award-source-note-banner`) בנוסח: *"🎯 מחפשים יותר מושבים, כיוון חזור בבונוס או תאריך אחר? הפעילו צייד בונוסים לחיפוש הזה"* + כפתור **`🎯 צור ציד מהחיפוש`**.
   - ‏לחיצה פותחת את טופס צייד הבונוסים ממולא מראש בכל פרמטרי החיפוש הנוכחי (יעדים עד 5, מצב חג או טווח תאריכים, טווח לילות, והרכב הנוסעים המושבים).
3. ‏**מתוך כרטיס מועדפים שאזל או אינו זמין (`SOLD_OUT` / `UNAVAILABLE` / `DATE_PASSED`)**:
   - ‏במדור המשני `"הצעות שאינן זמינות עוד"` שבמועדפים, כפתור ההזמנה מוסר לחלוטין ומוחלף בכפתור בונה: **`🎯 הפעל צייד בונוסים ליעד זה`**.
   - ‏עבור `SOLD_OUT` / `UNAVAILABLE` בתאריך עתידי: הטופס נפתח ממולא ביעד (`[destination_iata]`), חלון `max(today, departure_date - 3d)` עד `return_date + 3d`, טווח לילות `trip_nights ± 1`, מספר מושבים ומחלקה.
   - ‏עבור `DATE_PASSED` (תאריך שכבר חלף): הטופס **אינו** ממלא תאריכי עבר (שיידחו ב-`422`), אלא ממלא רק יעד, מחלקה ומספר מושבים ופותח בורר חג קרוב / תאריכים עתידיים.

#### ‏ה. תיקון כיתוב `(בקרוב)` בפרופיל וסנכרון דו-כיווני

- ‏האלמנט `#auth-notif-label-short` ב-`frontend/index.html:117` **שומר על ה-`id` המדויק** (נבדק ב-`tests/e2e/test_tier1_features.py:4874`) אך משנה את תוכנו מ-`(בקרוב)` ל:
  - ‏עברית (`data-he`): `🔔 שלחו לי גם מייל כשצייד הבונוסים מוצא מושבים`
  - ‏אנגלית (`data-en`): `🔔 Also email me when Bonus-Seat Hunter finds seats`
- ‏הודעת המשוב ב-`app.js:7950–7980` בעת כיבוי ההתראות מתעדכנת ל: `"התראות המייל של צייד הבונוסים כובו (המעקב בתוך האתר ממשיך לפעול)"`.
- ‏שינוי של `#input-notifications-opt-in` בחלונית החשבון (`PUT /api/v1/auth/notifications`) מעדכן בזמן אמת את חיווי המייל בסרגל דופק הסנכרון (`Sync Pulse Strip`) של צייד הבונוסים, ולהפך.

---

### ‏3.2 זרימת יצירת ציד (`Create Hunt Flow`)

‏טופס היצירה (`#m6-hunt-form`) זמין ישירות בתוך מסך צייד הבונוסים (קומפקטי ומתקפל כשהרשימה אינה ריקה, או פתוח אוטומטית כשיש 0 צידים או כשמגיעים מ-CTA של חיפוש/מועדפים). **אין בטופס אף שדה הדורש הקלדת קוד IATA ידנית.**

| ‏שדה בטופס | ‏תווית עברית | ‏רכיב UI וערכי ברירת מחדל | ‏כללי אימות ומיפוי ל-API |
|---|---|---|---|
| ‏**1. יעדים (חובה)** | ‏לאן תרצו לטוס? (עד 5 יעדים) | ‏בורר יעדים עברי עם שדה סינון חי (לפי עיר/מדינה/קוד), אייקוני `DESTINATION_ICONS`, וצ׳יפים הניתנים להסרה (משתמש ב-58 היעדים מתוך `#select-destination` למעט `ANYWHERE`). מציג צ׳יפים מהירים ליעדים פופולריים (רומא, אתונה, לונדון, פריז, בנגקוק, ניו יורק). | ‏שדה `destination_iatas`: מערך של `1..5` קודים מאושרים. מטרופולינים מתרחבים אוטומטית בצד שרת (`LON→LHR,LTN`, `NYC→JFK,EWR`, `MIA_AREA→MIA,FLL` וכו׳). |
| ‏**2. מתי? (חובה)** | ‏מתי תרצו לטוס? | ‏מתג 2 לשוניות: **✨ לפי חג וחופשה** (`HOLIDAY_DIRECT_INTENT`) מול **📅 טווח תאריכים** (`SPECIFIC_DATES`). בלשונית חגים מוצגת רשימת החגים הקרובים מ-`FVP_BRIDGE.getUpcomingHolidaysCatalog()` (ללא `BEST_YEAR_MAXIMIZER`) עם טווח התאריכים המשוער. בלשונית תאריכים: שני שדות `type="date"` (`dir="ltr"`, ברירת מחדל `+21` עד `+35` יום). | ‏שדה `date_selection_mode`: ערך `HOLIDAY_DIRECT_INTENT` (עם `holiday_code` + `target_year`) או `SPECIFIC_DATES` (עם `window_start_date` + `window_end_date`, חובה `end >= start` ו-`end >= today`). |
| ‏**3. נוסעים (חובה)** | ‏כמה מושבי בונוס נדרשים? | ‏מונה `−` / `+` (`1` עד `8`) הממולא אוטומטית מהרכב המשפחה דרך `buildHouseholdPassengerSummary()` — **מבוגרים + ילדים מגיל 2 + תינוק במושב (`INFANT_SEAT`)**, ללא תינוקות על הברכיים (`< 2`). כאשר `required_seats >= 3` נפתחת מיד הערת כנות בתוך הטופס: *"שימו לב: מחשבון אל על מציג עד `2+` מושבים. כשייפתחו `2+` מושבים נתריע מיד כדי שתוכלו לוודא באתר אל על שיש מקום לכל `N` הנוסעים."* | ‏שדה `required_seats`: שלם `1..8`. |
| ‏**4. מחלקות (חובה)** | ‏באיזו מחלקה לחפש? | ‏גלולות בחירה מרובה (`role="checkbox"`): תיירים (`ECONOMY` — ברירת מחדל), פרימיום (`PREMIUM`), עסקים (`BUSINESS`). חייבת להישאר לפחות מחלקה אחת מסומנת. | ‏שדה `preferred_cabins`: תת-קבוצה לא-ריקה של `ECONOMY` / `PREMIUM` / `BUSINESS`. |
| ‏**5. כיווני בונוס** | ‏העדפת כיוונים | ‏3 כפתורי רדיו חזותיים: **⇄ הלוך ושוב בבונוס** (`BOTH_DIRECTIONS` — מומלץ וברירת מחדל), **→/← גם כיוון אחד מתאים** (`ANY_DIRECTION`), **→ הלוך בלבד בבונוס** (`OUTBOUND_ONLY`). | ‏שדה `match_direction`: ערך `BOTH_DIRECTIONS`, `ANY_DIRECTION` או `OUTBOUND_ONLY`. |
| ‏**6. התראת מייל (אופציונלי)** | ‏שלחו לי גם מייל כשנמצאת התאמה | ‏מתג (Toggle) לא-חוסם המציג את כתובת ה-Gmail המאומתת (`dir="ltr"`). ברירת מחדל: מסומן אם `notifications_enabled == 1` ו-`email_configured == true`, אחרת כבוי כברירת מחדל כדי לא ליצור חיכוך. אם המשתמש מדליק את המתג בעוד `notifications_enabled == 0`, מופיעה הבהרה עדינה: *"סימון זה יפעיל התראות מייל עבור חשבונך — ניתן לכבות בכל רגע"* והשליחה מעבירה `enable_notifications: true` באותה בקשה. | ‏שדה `notify_email`: ערך `true` או `false`, יחד עם `enable_notifications: true` רק כשניתנה הסכמה מפורשת. |
| ‏**7. שם מותאם (אופציונלי)** | ‏שם לציד (אופציונלי) | ‏שדה טקסט חופשי (`maxlength="120"`). אם נשאר ריק, נוצר אוטומטית שם עברי קריא, למשל `"פסח 2027 · רומא, אתונה"`. | ‏שדה `alert_name`: עד 120 תווים. |
| ‏**8. הגדרות מתקדמות (`<details>`)** | ‏⚙️ אפשרויות מתקדמות (לילות, נקודות, שבת, סאן דור) | ‏מקופל כברירת מחדל לשמירה על פשטות: טווח לילות (`min_trip_nights`–`max_trip_nights`, ברירת מחדל `4–10` או מומלץ החג), תקרת נקודות מקסימלית לכרטיס (`max_points_per_ticket`, מוסבר בבירור שזה להלוך-ושוב במצב `BOTH_DIRECTIONS`), מתג שילוב מחלקות בין הלוך לחזור (`allow_split_cabin`, ברירת מחדל מופעל), מתג הימנעות משבת ויום כיפור (`avoid_shabbat_and_yom_kippur` — עם הסבר שיום כיפור בנתב״ג חסום תמיד), ומתג כלול טיסות סאן דור (`include_sundor_flights`, ברירת מחדל מופעל). | ‏מועבר ישירות כערכים תקניים ב-`POST` / `PATCH`. |

‏**בדיקה חיה מיידית בעת השליחה (`Immediate Live Evaluation`)**:
- ‏בעת לחיצה על **`🎯 הפעל צייד בונוסים`**, השרת שומר את הציד ו**מריץ מיד הערכה חיה** מול `elal_bonus_availability`.
- ‏**אם כבר יש מושבים פתוחים במאגר**: הציד חוזר מיד בסטטוס `TRIGGERED` עם `live_matches[]`, גולל אל הכרטיס החדש, פותח את ההתאמות החיות ומציג טוסט: `"🎉 הציד הופעל וכבר נמצאו N אפשרויות בונוס זמינות!"`.
- ‏**אם אין עדיין מושבים פתוחים**: הציד חוזר בסטטוס `ACTIVE` עם `last_checked_at = עכשיו`, ומציג כרטיס שקט ומרגיע: `"הציד הופעל ונבדק מול המלאי החי — נעדכן אותך מיד בסנכרון הבא שייפתחו בו מושבים."`

---

### ‏3.3 הקשר לסנכרונים ("סרגל דופק הסנכרון — `Sync Pulse Strip`")

‏משתמשים רבים אינם מבינים כיצד צייד הבונוסים "יודע" שמושבים נפתחו. **סרגל דופק הסנכרון (`#m6-sync-pulse-strip`)** פותר את הבעיה בשורה אחת ברורה בראש מסך צייד הבונוסים, המחברת בין מאגר אל על, מועד הבדיקה של כל ציד והפעולה היזומה:

- ‏**מקור הנתונים**: `SQLiteRepository.get_bonus_sync_diagnostics()` (`repository.py:1980–2251`), החושף את `last_bonus_sync_at` (`last_synced_at_utc`), `last_sync_age_hours`, ו-`sync_health_status` (`overall_status`: `fresh` / `partial` / `delayed` / `stale` / `empty`).
- ‏**תצוגת 5 מצבי הטריות בסרגל**:

| ‏מצב (`overall_status`) | ‏נקודת חיווי וצבע | ‏נוסח עברי בסרגל דופק הסנכרון |
|---|---|---|
| ‏מצב `fresh` (`<= 72h`, כיסוי פעיל) | ‏● ירוק `--pine-bridge` (`#0C7A60`) | ‏"מאגר אל על עודכן לאחרונה: <תאריך/שעה> · N צידים פעילים נבדקו" |
| ‏מצב `partial` (`<= 72h`, כיסוי חלקי) | ‏● ענבר `--brass-matmid` (`#C67A12`) | ‏"מאגר אל על עודכן חלקית ב-<תאריך/שעה> · חלק מהתקופות ממתינות לסנכרון" |
| ‏מצב `delayed` (`72h–168h`) | ‏● ענבר `--brass-matmid` (`#C67A12`) | ‏"מאגר אל על לא סונכרן כבר X ימים (עדכון אחרון: <תאריך>) · הבדיקה מתבצעת מול הנתונים האחרונים" |
| ‏מצב `stale` (`> 168h`) | ‏● אדום רך `--danger-ink` (`#991B1B`) | ‏"מאגר אל על ישן (מעל שבוע) · ייתכן שמושבים השתנו — מומלץ להמתין לסנכרון חדש" |
| ‏מצב `empty` (`0` שורות חיות) | ‏● אפור `--ink-muted` (`#60758F`) | ‏"טרם נטענו נתוני בונוס חיים למאגר · הצידים יופעלו אוטומטית מיד עם הסנכרון הראשון" |

- ‏**סנכרון אוטומטי מלא**: כל 3 נתיבי `POST /api/v1/elal-bonus/sync` (`rbd_payload`, `reconcile_live_bonus_slices` כולל פרוסות ריקות, ו-`sync_award_availability`) מפעילים אוטומטית הערכה מחדש של הצידים הפעילים, מעדכנים `last_checked_at` **גם לצידים עם 0 התאמות**, מנקים התאמות שאזלו, ושולחים מייל רק אם נפתחה התאמה חדשה או משודרגת. בנוסף רצה סריקת ביטחון כל 30 דקות דרך `plan-vacation check-alerts`.
- ‏**בדיקה יזומה בלחיצה (`↻ בדוק עכשיו`)**:
  - ‏בסרגל הדופק העליון: כפתור **`↻ בדוק עכשיו`** מריץ `POST /api/v1/alerts/check` לכל הצידים הפעילים של המשתמש.
  - ‏בכל כרטיס ציד: כפתור **`↻ בדוק עכשיו`** מריץ `POST /api/v1/alerts/<id>/check` לציד הספציפי ומציג בזמן אמת את שעת הבדיקה המעודכנת (`"נבדק עכשיו · 14:32"`).

---

### ‏3.4 התאמות והתראות (`In-App Match Inbox` + שכבת מייל אופציונלית)

#### ‏א. מחזור חיים סמנטי בן 4 מצבים

| ‏סטטוס DB/API (קנוני) | ‏תווית עברית בכרטיס | ‏צבע מסילת סטטוס (`4px` מימין ב-RTL) | ‏משמעות ותנאי מעבר |
|---|---|---|---|
| `TRIGGERED` | ‏🎉 נמצאה התאמה (+ תג "חדש" כש-`has_unseen_matches == true`) | ‏צבע `--pine-bridge` (`#0C7A60`) | ‏יש כרגע 1+ התאמות חיות במלאי אל על (`live_matches_count > 0`). ממשיך להיבדק בכל סנכרון! |
| `ACTIVE` | ‏● עוקב | ‏צבע `--azure-elal` (`#1452A6`) | ‏הציד פעיל ובטווח תאריכים עתידי, אך כרגע `live_matches_count == 0`. חוזר לכאן אוטומטית אם התאמה קודמת אזלה. |
| `PAUSED` | ‏⏸ מושהה | ‏צבע `--ink-muted` (`#60758F`, קו מקווקו עדין) | ‏המשתמש השהה את הציד (או לחץ הסרה במייל). אינו נבדק בסנכרונים ואינו נספר במכסת 15 הצידים הפעילים. |
| `EXPIRED` | ‏⌛ החלון חלף | ‏צבע `--brass-matmid` (`#C67A12`) | ‏תאריך הסיום (`window_end_date < today_utc`) עבר. אינו נבדק עוד; הכרטיס מציע **✏️ עדכון תאריכים** או **🗑 מחיקה**. |

#### ‏ב. תיבת ההתאמות החיה בתוך כרטיס הציד (`In-App Match Inbox`)

‏כאשר `live_matches_count > 0`, מגירת ההתאמות בתוך כרטיס הציד נפתחת אוטומטית ומציגה עד 6 ההתאמות המדורגות ביותר מתוך `live_matches[]`. כל שורת/כרטיס התאמה מציגה:
- ‏**יעד ומסלול**: אייקון + שם עיר בעברית (`רומא`, `לונדון`), צמד שדות מבודד ב-`dir="ltr"` (`TLV ⇄ FCO`, או `TLV → LHR · LTN → TLV` בזיווג מטרופוליני עם הבהרת *"חזרה משדה סמוך בלונדון"*).
- ‏**תאריכים, לילות ומספרי טיסה**: תאריכי המראה וחזרה, מספר לילות, ומספרי טיסה ושעות ב-`dir="ltr"` (`LY385 06:15–09:05`, `LY386 11:00–15:30`).
- ‏**מושבים ונקודות חיות**: דרגת מושבים לכל כיוון (`2+ מושבים` או `1 מושב`), מחלקה (`תיירים` / `פרימיום` / `עסקים` / `שילוב מחלקות`), ונקודות מינימליות לכרטיס (`החל מ-22,500 נק׳`). כאשר `requires_two_plus_verification == true` (כלומר `required_seats >= 3`), מופיע תג כנות ברור: **`2+ מושבים (לאימות בצ׳ק-אאוט)`**.
- ‏**4 פעולות בלחיצה אחת על ההתאמה**:
  1. ‏**✈️ להזמנה באל על**: פותח את `#booking-handoff-modal` דרך `window.FVP_BRIDGE.openBookingGuide(proposalKey)` (או קישור ישיר אם לא קיים `proposal` מלא).
  2. ‏**🔍 צפייה בחיפוש**: קורא ל-`window.FVP_BRIDGE.applySearchFromHuntOrMatch(...)` — מעדכן את טופס החיפוש ליעד ולתאריכים של ההתאמה, סוגר את `#m6-dedicated-view`, ומריץ חיפוש מלא כדי לראות את הכרטיס לצד מזג אוויר וחופשות משרד החינוך.
  3. ‏**♥ שמירה למועדפים**: שומר את ההצעה המתאימה ישירות למועדפים (`POST /api/v1/favorites`) כאשר מצורף אובייקט `proposal` חי.
  4. ‏**✓ סמן כנקרא** (ברמת כרטיס הציד, כשהתג "חדש" דולק): שולח `POST /api/v1/alerts/<id>/mark-seen`, שומר את טביעת האצבע ב-`last_seen_match_fingerprint`, ומכבה את תג ההתראה החדשה בלי למחוק או להשהות את הציד.

#### ‏ג. שכבת המייל האופציונלית וביטול רישום RFC 8058

- ‏**מתי נשלח מייל**: רק כאשר `notify_email == 1`, `users.notifications_enabled == 1`, `users.email_verified == 1`, שרת ה-SMTP מוגדר (`email_configured == true`), וקיימת התאמה חדשה או משודרגת.
- ‏**צינון ושדרוג (`Cooldown & Upgrade Override`)**: מנגנון ה-`cooldown_hours` (ברירת מחדל 24 שעות) חל **אך ורק על שליחת מיילים** — לעולם אינו מסתיר או מעכב התאמות בתוך האפליקציה! מייל עוקף צינון (`Upgrade Override`) אם ההתאמה השתדרגה מכיוון אחד ל-`ROUND_TRIP` או מ-`1` מושב ל-`2+` מושבים.
- ‏**קישור עומק במייל (`Deep-Link`)**: כפתור הפעולה הראשי במייל מוביל ל-`/?view=hunter&alert_id=<id>`, כך שעם הכניסה לאתר נפתח ישירות `#m6-dedicated-view` בטאב צייד הבונוסים כשהכרטיס הרלוונטי מודגש ופתוח על ההתאמות החיות.
- ‏**ניסיונות חוזרים ותקלות SMTP**: כשלון SMTP נרשם ב-`alert_deliveries` כ-`FAILED_SMTP` עם תקרת ניסיון חוזר של `retry_count < 2` (בסריקה הבאה), ולעולם אינו מונע את הצגת ההתאמות החיות באתר.
- ‏**הסרה בטוחה מרשימה (RFC 8058)**:
  - ‏בקשת `GET /api/v1/alerts/unsubscribe/<token>`: **לקריאה בלבד** (חסינה מפני סורקי קישורים של Gmail/Outlook) — מציגה דף אישור בעברית RTL עם כפתור `POST`.
  - ‏בקשת `POST /api/v1/alerts/unsubscribe/<token>`: משהה מיד את הציד (`status = 'PAUSED'`) ללא צורך בהתחברות, ועם `scope=all_notifications` מכבה גם את `users.notifications_enabled`. הטוקן **יציב** לכל אורך חיי הציד כך שגם קישור ממייל ישן יותר נשאר תקף.

---

### ‏3.5 ניהול צידים פעילים ומצבי ריקון (`Lifecycle & Empty States`)

- ‏**עריכה מלאה (`✏️ עריכה`)**: פותחת את טופס הציד (אינליין מעל הרשימה או בתוך הכרטיס) ממולא בכל ערכי הציד הנוכחיים (יעדים בעברית, חג/תאריכים, מושבים, מחלקות, כיוון, מייל ואפשרויות מתקדמות). שמירה שולחת `PATCH /api/v1/alerts/<id>`, מאפסת `last_matched_fingerprint` בשינוי קריטריונים ומריצה מיד בדיקה חיה מחדש.
- ‏**השהיה / הפעלה מחדש (`⏸ השהיה` / `▶ הפעלה`)**: שולח `PATCH /api/v1/alerts/<id>` עם `{ "status": "PAUSED" }` או `{ "status": "ACTIVE" }`. בהפעלה מחדש, השרת אוכף את המכסה של 15 צידים פעילים (`ACTIVE` + `TRIGGERED`) ומריץ בדיקה חיה מיידית.
- ‏**מחיקה עם אישור מוטמע (`🗑 מחיקה`)**: **לעולם לא מוחק בלחיצה אחת ולעולם לא קורא ל-`window.confirm()`!** לחיצה פותחת בתוך תחתית הכרטיס סרגל `.m6-inline-confirm-bar` (זהה חזותית ל-`#auth-delete-confirm-bar` הקיים):
  - ‏טקסט: `"למחוק לצמיתות את הציד '<שם הציד>'?"`
  - ‏כפתורים: **`כן, מחק`** (`btn-danger-confirm` ב-`--danger-ink`) ו-**`ביטול`** (`btn-secondary`).
- ‏**מצבי ריקון והכוונה (Empty States as Direction)**:
  1. ‏**משתמש אורח (לא מחובר)**: כרטיס פתיחה שקט המסביר במשפט אחד שצייד הבונוסים שומר מעקב אישי בחשבון ה-Gmail שלך, עם כפתור **`התחברות עם Gmail להפעלת צייד הבונוסים`** השומר את הכוונה ב-`sessionStorage['fvp_pending_oauth_intent_v2']` (תוקף 10 דקות) וחוזר אוטומטית למסך הצייד (או משלים יצירת ציד שהותחלה מחיפוש) ללא אובדן פרטים.
  2. ‏**משתמש מחובר עם 0 צידים**: סרגל דופק הסנכרון גלוי בראש המסך, מתחתיו טופס היצירה פתוח ומוכן לשימוש, וצ׳יפים של 3 תבניות מהירות בלחיצה אחת (למשל: `"פסח הקרוב · רומא ואתונה"`, `"חופש גדול · לונדון ופריז"`, `"סוכות · בנגקוק"`).
  3. ‏**ציד פעיל שטרם מצא התאמות (`ACTIVE`, `live_matches_count == 0`)**: שורה רגועה וברורה בתוך הכרטיס: `"נבדק מול המלאי החי ב-<שעה> — טרם נפתחו מושבים תואמים. נבדוק שוב אוטומטית בסנכרון הבא."` + אפשרות מהירה ללחוץ `✏️ הרחבת קריטריונים`.

---

## ‏4. חוזי API ומודל נתונים (`Backend, Schema & Frontend Bridge Contracts`)

### ‏4.1 טבלת יישור חוזים קנונית (`Canonical Contract Reconciliation`)

‏כדי למנוע כל פער בין קיצורי הפרוזה ב-`PROJECT.md:137–138` לבין אילוצי `CHECK` האמיתיים של SQLite ב-`backend/app/db/schema.sql:442–475` וב-`backend/app/alert_service.py`, **הטבלה הבאה היא מקור האמת המחייב עבור `M4` ו-`M5`**:

| ‏מושג | ‏שם מקוצר ב-`PROJECT.md` | ‏שם קנוני מחייב ב-DB וב-API (מקור האמת!) | ‏תאימות קלט (`POST`/`PATCH`) ותצוגת UI |
|---|---|---|---|
| ‏מצב תאריכים ידניים | `EXPLICIT_DATES` | ‏ערך **`SPECIFIC_DATES`** (`schema.sql:449` `CHECK` אוכף זאת!) | ‏התשובה תמיד מחזירה `SPECIFIC_DATES`. בצד השרת (`M4`) מותר לנרמל קלט נכנס `EXPLICIT_DATES → SPECIFIC_DATES` לנוחות. |
| ‏סטטוס ציד עם התאמות חיות | `MATCHED` / `TRIGGERED` | ‏ערך **`TRIGGERED`** (`schema.sql:466` `CHECK` אוכף זאת!) | ‏ה-DB וה-API שומרים ומחזירים `status: "TRIGGERED"` (לצד `live_matches_count > 0` ו-`has_unseen_matches`). ה-UI מציג תווית עברית `"🎉 נמצאה התאמה"`. |
| ‏שם הציד | `name` | **`alert_name`** (`schema.sql:445`) | ‏התשובה מחזירה `alert_name`. קלט `POST`/`PATCH` מקבל `alert_name` (וכן alias אופציונלי `name`). |
| ‏מספר מושבים נדרש | `min_seats_required` | **`required_seats`** (`schema.sql:456`) | ‏התשובה מחזירה `required_seats`. קלט `POST`/`PATCH` מקבל `required_seats` (וכן alias אופציונלי `min_seats_required`). |
| ‏מחלקות מועדפות | `cabins` | **`preferred_cabins`** (`preferred_cabins_json`, `schema.sql:460`) | ‏התשובה מחזירה `preferred_cabins`. קלט `POST`/`PATCH` מקבל `preferred_cabins` (וכן alias אופציונלי `cabins`). |
| ‏קוד חג סוף יוני | ‏לא הופיע ב-`_HOLIDAY_LABELS_HE` | **`SUMMER_JUNE_20_30`** (`index.html:398`) | ‏ב-`M4` יש להוסיף `SUMMER_JUNE_20_30: "תחילת החופש הגדול (20–30 ביוני)"` אל `_HOLIDAY_LABELS_HE` ואל `_resolve_holiday_window()` (טווח 20–30 ביוני) לתאימות 100% עם הפרונטאנד. |

### ‏4.2 סכמת מסד הנתונים SQLite (`saved_alerts` ו-`alert_deliveries`)

‏טבלת `saved_alerts` מכילה **30 עמודות קיימות** (`backend/app/db/schema.sql:442–475`) + **4 עמודות חדשות** (סה״כ **34 עמודות**), הממוגרטות באופן אידמפוטנטי דרך `PRAGMA table_info(saved_alerts)` + `ALTER TABLE` בתוך `SQLiteRepository._ensure_schema()`:

```sql
-- 4 new columns added to saved_alerts (total 34 columns)
ALTER TABLE saved_alerts ADD COLUMN notify_email INTEGER NOT NULL DEFAULT 1 CHECK (notify_email IN (0, 1));
ALTER TABLE saved_alerts ADD COLUMN last_seen_match_fingerprint TEXT;
ALTER TABLE saved_alerts ADD COLUMN live_matches_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE saved_alerts ADD COLUMN last_matched_at TEXT;

-- Index predicate MUST cover both ACTIVE and TRIGGERED hunts evaluated on sync:
DROP INDEX IF EXISTS idx_saved_alerts_active_window;
CREATE INDEX IF NOT EXISTS idx_saved_alerts_active_window
    ON saved_alerts(status, window_start_date, window_end_date)
    WHERE status IN ('ACTIVE', 'TRIGGERED');
```

‏**סיכום שתי הטבלאות (בשני קבצי `schema.sql` הזהים בית-לבית)**:
- ‏**טבלת `saved_alerts` (34 עמודות)**: `id`, `user_id`, `alert_name`, `origin_iata`, `destination_iatas_json`, `expanded_airport_iatas_json`, `date_selection_mode`, `holiday_code`, `target_year`, `window_start_date`, `window_end_date`, `min_trip_nights`, `max_trip_nights`, `required_seats`, `match_direction`, `preferred_cabins_json`, `allow_split_cabin`, `include_sundor_flights`, `avoid_shabbat_and_yom_kippur`, `max_points_per_ticket`, `created_from_zero_bonus`, `status`, `cooldown_hours`, `last_checked_at`, `last_matched_fingerprint`, `last_notified_at`, `notification_count`, `unsubscribe_token_sha256`, `created_at`, `updated_at`, **`notify_email`**, **`last_seen_match_fingerprint`**, **`live_matches_count`**, **`last_matched_at`**.
- ‏**טבלת `alert_deliveries` (9 עמודות, ללא שינוי סכמה)**: `id`, `alert_id` (`ON DELETE CASCADE`), `user_id` (`ON DELETE CASCADE`), `match_fingerprint`, `matched_flights_json`, `delivery_status` (`SENT` \| `SKIPPED_OPT_OUT` \| `SKIPPED_COOLDOWN` \| `FAILED_SMTP` \| `TEST_OUTBOX`), `retry_count` (`0..3`), `error_code`, `sent_at`.

### ‏4.3 מפרט מלא של נקודות הקצה (`REST API Contracts`)

‏כל הנתיבים המשנים מצב (`POST`, `PATCH`, `DELETE`) מחייבים סשן מאומת (`__Host-fvp_session`) וכותרת `X-CSRF-Token` תקפה, וכל התשובות מוגשות עם `Cache-Control: no-store, private` (ללא `Access-Control-Allow-Origin: *`).

#### ‏1. רשימת הצידים ותיבת ההתאמות החיה (`GET /api/v1/alerts`)

‏מבצע פתרון חי של `live_matches` לכל ציד `ACTIVE`/`TRIGGERED` מול `elal_bonus_availability`, מסמן חלונות שחלפו כ-`EXPIRED`, ומחזיר מעטפת עשירה עבור ה-UI וסרגל דופק הסנכרון:

```json
{
  "alerts": [
    {
      "id": "9f2a1d40-8b1c-4e3a-9f12-0a1b2c3d4e5f",
      "alert_name": "פסח 2027 · רומא, אתונה",
      "origin_iata": "TLV",
      "destination_iatas": ["ROM", "ATH"],
      "expanded_airport_iatas": ["FCO", "ATH"],
      "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
      "holiday_code": "PESACH",
      "holiday_label_he": "פסח",
      "target_year": 2027,
      "window_start_date": "2027-04-12",
      "window_end_date": "2027-04-28",
      "min_trip_nights": 4,
      "max_trip_nights": 7,
      "required_seats": 4,
      "match_direction": "BOTH_DIRECTIONS",
      "preferred_cabins": ["ECONOMY"],
      "allow_split_cabin": true,
      "include_sundor_flights": true,
      "avoid_shabbat_and_yom_kippur": false,
      "max_points_per_ticket": 35000,
      "created_from_zero_bonus": false,
      "notify_email": true,
      "cooldown_hours": 24,
      "status": "TRIGGERED",
      "live_matches_count": 2,
      "has_unseen_matches": true,
      "last_checked_at": "2026-11-28T06:15:10Z",
      "last_matched_at": "2026-11-28T06:15:10Z",
      "last_matched_fingerprint": "a3f9...",
      "last_seen_match_fingerprint": null,
      "last_notified_at": "2026-11-28T06:15:12Z",
      "notification_count": 1,
      "last_delivery": {
        "delivery_status": "SENT",
        "sent_at": "2026-11-28T06:15:12Z",
        "error_code": null
      },
      "live_matches": [
        {
          "match_type": "ROUND_TRIP",
          "destination_iata": "FCO",
          "return_origin_iata": "FCO",
          "is_cross_airport_metro": false,
          "destination_city_he": "רומא",
          "destination_city_en": "Rome",
          "departure_date": "2027-04-14",
          "return_date": "2027-04-19",
          "trip_nights": 5,
          "cabin": "ECONOMY",
          "match_strategy": "TWO_PLUS_SINGLE_CABIN",
          "outbound_flight": {
            "flight_number": "LY385",
            "operating_carrier": "LY",
            "origin_iata": "TLV",
            "destination_iata": "FCO",
            "flight_date": "2027-04-14",
            "departure_time_local": "06:15",
            "arrival_time_local": "09:05"
          },
          "inbound_flight": {
            "flight_number": "LY386",
            "operating_carrier": "LY",
            "origin_iata": "FCO",
            "destination_iata": "TLV",
            "flight_date": "2027-04-19",
            "departure_time_local": "11:00",
            "arrival_time_local": "15:30"
          },
          "outbound_seats": 2,
          "inbound_seats": 2,
          "outbound_is_two_plus": true,
          "inbound_is_two_plus": true,
          "seat_tier": "2+",
          "requires_two_plus_verification": true,
          "min_points_per_bonus_ticket": 22500,
          "min_points_basis": "ROUND_TRIP",
          "booking_url": "https://www.elal.com/...",
          "google_flights_url": "https://www.google.com/travel/flights?...",
          "proposal": null
        }
      ],
      "created_at": "2026-11-27T18:00:00Z",
      "updated_at": "2026-11-28T06:15:10Z"
    }
  ],
  "total_unseen_matches": 1,
  "active_count": 3,
  "matched_count": 1,
  "max_active": 15,
  "last_bonus_sync_at": "2026-11-28T06:15:00Z",
  "last_sync_age_hours": 2.4,
  "sync_health_status": "fresh",
  "notifications_enabled": true,
  "email_configured": true,
  "notification_email": "family@gmail.com",
  "email_verified": true
}
```

‏*הערה על השדה `proposal` בתוך `live_matches[]`*: במידת האפשר (כאשר ניתן להרכיב אובייקט תואם `VacationOptionProposal` או בסיס שמירה למועדפים), `M4` מצרף `proposal` המאפשר פתיחה ישירה של `#booking-handoff-modal` ושמירה למועדפים; כאשר הוא `null`, ה-UI מציג את כרטיס ההתאמה המלא מתוך שדות ה-`live_matches[]` עצמם וכפתור `"🔍 צפייה בחיפוש"` טוען את החיפוש המלא ב-1 קליק.

‏*הערת מיון וטסטים עבור `M4`*: בתוך `list_alerts()` (`backend/app/alert_service.py:463`) יש להפוך את סדר ה-`ORDER BY` ל-`WHEN 'TRIGGERED' THEN 0 WHEN 'ACTIVE' THEN 1 WHEN 'PAUSED' THEN 2 ELSE 3 END` כך שצידים עם התאמות חיות יוצגו תמיד בראש הרשימה, ובהתאם לעדכן את `tests/test_m6_shortlist_and_alerts.py:301` לצפות ל-`"TRIGGERED"` (במקום `"ACTIVE"`) לאחר הרצת `evaluate_alerts()`.

#### ‏2. יצירת ציד + בדיקה חיה מיידית (`POST /api/v1/alerts`)

```json
{
  "alert_name": "",
  "origin_iata": "TLV",
  "destination_iatas": ["ROM", "ATH"],
  "date_selection_mode": "HOLIDAY_DIRECT_INTENT",
  "holiday_code": "PESACH",
  "target_year": 2027,
  "min_trip_nights": 4,
  "max_trip_nights": 7,
  "required_seats": 4,
  "match_direction": "BOTH_DIRECTIONS",
  "preferred_cabins": ["ECONOMY"],
  "allow_split_cabin": true,
  "include_sundor_flights": true,
  "avoid_shabbat_and_yom_kippur": false,
  "max_points_per_ticket": 35000,
  "notify_email": false,
  "enable_notifications": false,
  "created_from_zero_bonus": false
}
```

- ‏**תשובת הצלחה (`201 Created`)**: מחזירה את אובייקט הציד המלא **לאחר בדיקה חיה מיידית** (`status` הוא `TRIGGERED` אם נמצאו התאמות או `ACTIVE` אם `0`, `last_checked_at` מעודכן, ו-`live_matches[]` מאוכלס). פולטת אירוע אנליטיקס `alert_created`.
- ‏**טבלת שגיאות HTTP**:

| ‏קוד HTTP | ‏קוד שגיאה (`error`) | ‏תנאי הפעלה | ‏שדות נוספים והתנהגות UI |
|---|---|---|---|
| `401` | `unauthorized` | ‏משתמש לא מחובר. | ‏שומר טיוטה ב-`fvp_pending_oauth_intent_v2` ומפנה להתחברות Gmail. |
| `403` | `csrf_invalid` / `email_not_verified` | ‏חסר `X-CSRF-Token` תקין, או `notify_email: true` לחשבון שכתובת המייל שלו אינה מאומתת. | ‏הודעה ברורה בעברית ללא קריסה. |
| `409` | `duplicate_alert` | ‏קיים כבר ציד פעיל (`ACTIVE`/`TRIGGERED`) זהה ל-(מוצא, יעדים ממוינים, חלון תאריכים, לילות, מושבים, מחלקות ממוינות, כיוון). | ‏כולל `existing_alert_id`. ה-UI סוגר טופס, גולל אל הכרטיס הקיים ומדגיש אותו עם טוסט `"ציד זהה כבר פעיל אצלך"`. |
| `409` | `notifications_opt_in_required` | ‏הגדרה של `notify_email: true` כאשר `users.notifications_enabled == 0` ו-`enable_notifications` אינו `true`. | ‏מציג בחירה ברורה: להפעיל התראות מייל או להמשיך למעקב באתר בלבד (`notify_email: false`). |
| `409` | `alert_limit_reached` | ‏למשתמש יש כבר `15` צידים בסטטוס `ACTIVE` או `TRIGGERED`. | ‏מנחה להשהות או למחוק ציד קיים. |
| `422` | `invalid_destinations` / `invalid_dates` / `invalid_cabins` / `invalid_seats` | ‏יעדים ריקים/`ANYWHERE`/>5, תאריך סיום בעבר או לפני התחלה, מחלקות ריקות, מושבים מחוץ ל-`1..8`. | ‏מדגיש את השדה השגוי בטופס בעברית פשוטה. |

#### ‏3. עריכה מלאה והשהיה/חידוש (`PATCH /api/v1/alerts/<id>`)

- ‏**שדות הניתנים לעריכה**: כל שדות היצירה (`alert_name`, `destination_iatas`, `date_selection_mode`, `holiday_code`, `target_year`, `window_start_date`, `window_end_date`, `min_trip_nights`, `max_trip_nights`, `required_seats`, `match_direction`, `preferred_cabins`, `allow_split_cabin`, `include_sundor_flights`, `avoid_shabbat_and_yom_kippur`, `max_points_per_ticket`, `cooldown_hours`, `notify_email`, `enable_notifications`) + שינוי `status` (`ACTIVE` \| `PAUSED`).
- ‏**כללי שרת מחייבים**:
  1. ‏אימות בעלות קשיח (`WHERE id = ? AND user_id = ?`, אחרת `404 not_found`).
  2. ‏בחידוש `PAUSED → ACTIVE` (או `EXPIRED → ACTIVE` לאחר עדכון תאריכים עתידיים): בדיקת מכסת `15` צידים פעילים (`ACTIVE` + `TRIGGERED`), אחרת `409 alert_limit_reached`.
  3. ‏בדיקת כפילות מול צידים אחרים של אותו משתמש (`409 duplicate_alert`).
  4. ‏אם השתנה אחד מקריטריוני החיפוש: איפוס `last_matched_fingerprint = NULL` ו-`last_seen_match_fingerprint = NULL`, והרצת **בדיקה חיה מיידית** אם הציד פעיל (`200 OK` עם `live_matches[]` מעודכנים).

#### ‏4. בדיקה יזומה עכשיו (`POST /api/v1/alerts/<id>/check` ו-`POST /api/v1/alerts/check`)

- ‏נקודת הקצה `POST /api/v1/alerts/<id>/check`: מריץ הערכה חיה מיידית לציד הספציפי (אם הוא בסטטוס `ACTIVE` או `TRIGGERED`), מעדכן `last_checked_at`, `live_matches_count`, `last_matched_at` ו-`status` (`TRIGGERED`/`ACTIVE`/`EXPIRED`), ומחזיר `200 OK`. קריאה אל `/check` עבור ציד בסטטוס `PAUSED` או `EXPIRED` מחזירה `200 OK` אידמפוטנטי (`no-op`) עם אובייקט הציד ללא שינוי (אינה מפעילה מחדש ציד מושהה ואינה מחזירה `500`):
  ```json
  {
    "alert": {
      "id": "9f2a1d40-8b1c-4e3a-9f12-0a1b2c3d4e5f",
      "alert_name": "פסח 2027 · רומא, אתונה",
      "status": "ACTIVE",
      "live_matches_count": 0,
      "has_unseen_matches": false,
      "last_checked_at": "2026-11-28T14:32:00Z",
      "last_matched_at": null,
      "live_matches": []
    },
    "checked_at": "2026-11-28T14:32:00Z",
    "last_bonus_sync_at": "2026-11-28T06:15:00Z"
  }
  ```
- ‏נקודת הקצה `POST /api/v1/alerts/check`: מריץ הערכה חיה לכל הצידים הלא-מושהים של המשתמש ומחזיר `200 OK` במבנה הזהה ל-`GET /api/v1/alerts` + `"checked_at"`.

#### ‏5. סימון התאמות כנקראות (`POST /api/v1/alerts/<id>/mark-seen`)

- ‏שומר את טביעת האצבע החיה הנוכחית (`last_matched_fingerprint`) לתוך `last_seen_match_fingerprint`.
- ‏מחזיר `200 OK` עם `{"alert": {"id": "9f2a1d40-8b1c-4e3a-9f12-0a1b2c3d4e5f", "has_unseen_matches": false, "last_seen_match_fingerprint": "a3f9..."}, "total_unseen_matches": 0}`. אם בעתיד תיפתח התאמה חדשה או תשתנה טביעת האצבע, `has_unseen_matches` יידלק שוב אוטומטית.

#### ‏6. מחיקת ציד וביטול רישום (`DELETE /api/v1/alerts/<id>`, `GET`/`POST /api/v1/alerts/unsubscribe/<token>`)

- ‏נקודת הקצה `DELETE /api/v1/alerts/<id>`: מוחקת לצמיתות (כולל `ON DELETE CASCADE` על `alert_deliveries`), מחזירה `200 OK` `{ "deleted": true, "id": "..." }` (או `404` אם לא שייך למשתמש).
- ‏נקודת הקצה `GET /api/v1/alerts/unsubscribe/<token>`: **לקריאה בלבד** — מחזירה עמוד HTML בעברית RTL עם כפתור אישור `POST` (או `404` לטוקן לא תקף).
- ‏נקודת הקצה `POST /api/v1/alerts/unsubscribe/<token>`: משהה את הציד (`status = 'PAUSED'`) ומכבה התראות חשבון אם `scope=all_notifications`; מחזירה HTML או JSON (`Accept: application/json`) ללא צורך בהתחברות.

---

### ‏4.4 מטריצת הסכמת מייל (`notify_email` × `notifications_enabled` × `enable_notifications`)

| ‏ערך `notify_email` | ‏מצב `users.notifications_enabled` | ‏ערך `enable_notifications` | ‏תוצאת `POST`/`PATCH` | ‏התנהגות |
|---|---|---|---|---|
| `false` | ‏ערך `0` או `1` | ‏לא משנה | **`201` / `200`** | ‏מעקב חי בתוך האפליקציה בלבד. אפס חסימת `409` ואפס שליחת מייל לציד זה. |
| ‏ערך `true` (או הושמט) | `1` | ‏לא משנה | **`201` / `200`** | ‏מעקב בתוך האפליקציה + שליחת מייל כשיימצאו מושבים (אם SMTP מוגדר). |
| ‏ערך `true` (או הושמט) | `0` | `true` | **`201` / `200`** | ‏עדכון אטומי `users.notifications_enabled = 1` + יצירה/עדכון של הציד עם מייל פעיל. |
| ‏ערך `true` (או הושמט) | `0` | ‏ערך `false` או הושמט | **`409 notifications_opt_in_required`** | ‏משמר אפס הסכמה שקטה ותאימות לטסטים קיימים; ה-UI מציע לאשר מייל או לעבור למעקב באתר בלבד. |

---

### ‏4.5 חוזה אינטגרציית הסנכרון (3 נתיבי `sync` + `TestClient` Fallback)

‏בנקודת הקצה `POST /api/v1/elal-bonus/sync` (`backend/app/api/v1/endpoints.py:2140–2313`) חייבת להתבצע קריאה מאוחדת להערכת הצידים בכל 3 הענפים:

1. ‏**ענף `rbd_payload` (עם או בלי `reconcile_slices`)**: אוסף איחוד היעדים וטווח התאריכים מתוך `imported_rows` **וגם** מתוך `validated_slices` (כך שגם אם `imported_rows` ריק אך `reconciled_cnt > 0`, ההערכה רצה ומנקה התאמות שאזלו!).
2. ‏**ענף `has_reconcile_slices` הריק (`RECONCILED_EMPTY_SLICE`, שורות `2255–2271`)**: מפעיל הערכת צידים עבור היעדים והתאריכים שנוקו כדי להסיר מיידית התאמות שאזלו ולהחזיר צידים מ-`TRIGGERED` ל-`ACTIVE`.
3. ‏**ענף `elal_adapter.sync_award_availability()` (`שורות 2273–2313`)**: מפעיל הערכת צידים עבור היעדים המורחבים וטווח התאריכים שסונכרנו בצד השרת.

‏**חוק הרצה אסינכרוני מול סינכרוני (`AlertEvaluatorWorker`)**:
- ‏בייצור (`ThreadingHTTPServer` שבו `self.alert_worker._started == True`): דחיפה לתור אסינכרוני (`self.alert_worker.enqueue(...)`) כדי שזמן התגובה לתוסף Chrome ולסקריפט iOS יישאר `< 100ms`.
- ‏בבדיקות אוטומטיות (`VacationPlannerTestClient` שבו `self.alert_worker._started == False`): קריאה **סינכרונית** ל-`self.alert_service.evaluate_alerts(...)` באותו תהליך, כך שטסטי E2E הקוראים ל-`POST /api/v1/elal-bonus/sync` ולאחר מכן ל-`GET /api/v1/alerts` יקבלו תוצאות מעודכנות ומיידיות בלי `sleep` ובלי תלות בתהליכון רקע.

---

### ‏4.6 חוזה הגשר בצד הלקוח (`window.FVP_BRIDGE` & `window.FVP_M6`)

‏כדי למנוע שכפול קוד בין `app.js` ל-`m6_features.js` ולהבטיח שכרטיס החיפוש, כרטיס המועדפים ופעולות ההתאמה בצייד הבונוסים חולקים את אותם רכיבים:

- ‏**מתודות `window.FVP_BRIDGE` (חושף `frontend/src/app.js` עבור `m6_features.js`)**:
  - ‏מתודות בסיס: `getState()`, `apiGet(path)`, `apiSend(method, path, body)`.
  - ‏מתודות רינדור הכרטיס המלא: `renderProposalCardHtml(proposal, opts)` + `registerProposal(key, proposal)` (מנוע רינדור כרטיס העלייה למטוס המלא + `proposalRegistry` לפי `data-proposal-key`).
  - ‏מתודות פתיחת מודלים: `openSharePlanModal(proposalKey)` ו-`openBookingGuide(proposalKey)` — כאשר `openBookingGuide(proposalKey)` עוטפת את הפונקציה הקיימת `openBookingHandoffModal(proposal, opts)` (`frontend/src/app.js:3999`), ושתי המתודות בודקות קודם את `proposalRegistry` ואחר כך את אינדקס תוצאות החיפוש.
  - ‏מתודת קטלוג יעדים: `getDestinationCatalog()` → מערך 58 היעדים מתוך `#select-destination` (ללא `ANYWHERE`), עם `{ code, labelHe, labelEn, shortHe, shortEn, icon }`.
  - ‏מתודת קטלוג חגים: `getUpcomingHolidaysCatalog()` → מערך החגים הקרובים הפעילים (MoE או Workplace, ללא `BEST_YEAR_MAXIMIZER`).
  - ‏מתודת הרכב נוסעים: `getSeatedPassengersSummary()` → האצלה ל-`buildHouseholdPassengerSummary(state.profile, null, state.locale === 'he')`.
  - ‏מתודת מעבר לחיפוש: `applySearchFromHuntOrMatch(params)` → ממלא יעד, חג/תאריכים ולילות, סוגר את `#m6-dedicated-view`, ומריץ `runVacationSearch()`.
- ‏**מתודות `window.FVP_M6` (חושף `frontend/src/m6_features.js` עבור `app.js`)**:
  - ‏אירועי מחזור חיים: `onAuthLoaded(authState)`, `onProposalsRendered(ctx)`, `onLocaleChanged(locale)`.
  - ‏אירועי אנליטיקס: `onOpenProposal(proposal)`, `onOutboundBookingClick(meta)`, `sendBeaconEvent(type, meta)`.
  - ‏ניווט משטח העבודה: `openFavoritesView()`, `openHunterView(prefillContext)`, `closeDedicatedWorkspace()`, `navigateToPath(path)`.

---

## ‏5. מקרי קצה ומדיניות טיפול (`Edge Cases Matrix`)

‏כל 16 מקרי הקצה הבאים הם דרישות דטרמיניסטיות מחייבות עבור `M4` (צד שרת), `M5` (צד לקוח) ו-`M6` (בדיקות ואימות):

| # | ‏מקרה קצה (`Edge Case`) | ‏טריגר / קלט | ‏התנהגות צד שרת (`M4`) | ‏חוויית משתמש (`M5`) | ‏אימות נדרש בטסטים |
|---|---|---|---|---|---|
| 1 | ‏**מושבים כבר קיימים בעת היצירה** | ‏בקשת `POST /api/v1/alerts` כשיש כבר טיסות `#live` תואמות ב-DB. | ‏מריץ בדיקה מיידית בתוך `create_alert()`, שומר `status='TRIGGERED'`, `live_matches_count > 0`, `last_checked_at=now`, ומחזיר `live_matches[]`. | ‏מציג מיד כרטיס ירוק פתוח עם ההתאמות וטוסט `"הציד הופעל וכבר נמצאו אפשרויות!"`. | ‏קריאת `POST /api/v1/alerts` מחזירה `201` עם `status=="TRIGGERED"`, `len(live_matches)>=1` ו-`last_checked_at is not None`. |
| 2 | ‏**סנכרון עם 0 התאמות** | ‏ציד פעיל שאין עבורו אף טיסה תואמת במאגר בזמן סנכרון. | ‏מעדכן `last_checked_at = now_iso` לכל הצידים הפעילים (`ACTIVE`/`TRIGGERED`) גם ללא מועמדים ב-`INNER JOIN`. | ‏מציג `"נבדק מול המלאי החי ב-<שעה> — טרם נפתחו מושבים"`. | ‏לאחר sync או `/check`, `last_checked_at` מתעדכן ואינו `NULL`. |
| 3 | ‏**מושבים אזלו אחרי התאמה קודמת** | ‏סנכרון 1 מוסיף `LY385`/`LY386` (מתאים); סנכרון 2 שולח `reconcile_slices` ריק שמוחק אותן. | ‏ענף `reconcile_slices` הריק מפעיל הערכה; הציד חוזר ל-`status='ACTIVE'`, `live_matches_count=0`, `live_matches=[]`, `last_matched_fingerprint=NULL`. | ‏תג `"נמצאה התאמה"` נעלם מיד והכרטיס חוזר למצב `"● עוקב"` ללא הצגת טיסה אזלה. | ‏קריאת `GET /api/v1/alerts` אחרי reconcile ריק מחזירה `status=="ACTIVE"` ו-`live_matches==[]`. |
| 4 | ‏**ציד כפול זהה** | ‏המשתמש שולח שוב אותם יעדים, חלון תאריכים, לילות, מושבים, מחלקות וכיוון. | ‏חוסם כפילות מול צידים פעילים (`ACTIVE`/`TRIGGERED`) ומחזיר `409 duplicate_alert` כולל `existing_alert_id`. | ‏סוגר טופס, גולל אל הכרטיס הקיים, מדגיש אותו ל-2 שניות ומציג טוסט עברי ברור. | ‏שליחה כפולה מחזירה `409` עם `existing_alert_id` ומספר הצידים ב-DB אינו גדל. |
| 5 | ‏**יצירת ציד מחיפוש `ANYWHERE`** | ‏משתמש חיפש `"כל היעדים (ANYWHERE)"` ולוחץ להפעיל צייד בונוסים. | ‏נקודת הקצה `POST /api/v1/alerts` ממשיכה לדחות `ANYWHERE`/`[]` עם `422 invalid_destinations`. | ‏הממשק מזהה `destination_iatas == []`, **אינו** ממלא `"ROM"` בשקט, אלא פותח בורר יעדים עברי עם צ׳יפים מהירים לבחירת 1–5 ערים. | ‏טסט E2E מוודא שבחיפוש `ANYWHERE` אין שליחה עיוורת של `"ROM"` ושהבורר העברי מבקש לבחור יעד. |
| 6 | ‏**שרת SMTP לא מוגדר או נכשל** | ‏סביבה ללא משתני SMTP (`email_configured == false`) או שגיאת שרת דוא״ל (`FAILED_SMTP`). | ‏רושם `FAILED_SMTP` (עם ניסיון חוזר `< 2`) אך **שומר ומחזיר מלא את `live_matches[]`**, `status='TRIGGERED'` ו-`email_configured: false`. | ‏תיבת ההתאמות באתר עובדת ב-100%; בסרגל המייל מוצג בכנות *"מעקב באתר פעיל; שליחת מייל תפעל עם חיבור שרת דוא״ל"*. | ‏התאמות חיות מוצגות ומזוהות ב-`GET /api/v1/alerts` גם כש-SMTP כבוי או מחזיר שגיאה. |
| 7 | ‏**סגירת נתב״ג ביום כיפור וסינון שבת** | ‏טיסה הממריאה או נוחתת ב-`TLV` בערב יום כיפור `>= 13:00` או ביום כיפור `<= 22:30` (כולל נחיתת לילה), או טיסת שבת. | ‏**תמיד** פוסל טיסות הנוגעות בסגירת יום כיפור ב-`TLV` דרך `is_tlv_yom_kippur_closure` / `is_itinerary_blocked_by_tlv_yom_kippur` (תוך **התרת** שהייה בחו״ל על יום כיפור!); כש-`avoid_shabbat_and_yom_kippur=1` פוסל גם המראות ונחיתות בשבת (שישי `>= 14:00` עד מוצ״ש `< 20:30`). | ‏מתג שבת/יום כיפור בהגדרות המתקדמות מסביר שטיסות ביום כיפור מנתב״ג מסוננות אוטומטית תמיד. | ‏טיסת `TLV` בערב/יום כיפור נפסלת גם כש-`avoid_shabbat_and_yom_kippur=0`; חופשה שיוצאת לפני כיפור וחוזרת אחריו מתאימה. |
| 8 | ‏**זיווג הלוך-ושוב מטרופוליני** | ‏ציד ל-`["LON"]` (או `["NYC"]`, `["MIA_AREA"]`); במלאי יש הלוך `TLV→LHR` וחזור `LTN→TLV`. | ‏מזווג טיסות הלוך וחזור כשהן שייכות לאותה קבוצת מטרופולין ב-`METRO_IATA_EXPANSION`, רושם `return_origin_iata="LTN"` ו-`is_cross_airport_metro=true`. | ‏מציג בבירור `TLV → LHR · LTN → TLV` + תווית `"חזרה משדה סמוך בלונדון"`. | ‏ציד `["LON"]` עם `LHR` הלוך ו-`LTN` חזור מייצר התאמת `ROUND_TRIP` תקינה. |
| 9 | ‏**חלון תאריכים שפג ומועדף `DATE_PASSED`** | ‏תנאי `window_end_date < today_utc`, או לחיצה על הפעלת צייד ממועדף שתאריכו כבר עבר. | ‏מעביר אוטומטית צידים בסטטוס `ACTIVE`/`TRIGGERED` ש-`window_end_date < today` ל-`EXPIRED`; `POST` על תאריכי עבר מחזיר `422`. | ‏כרטיס `EXPIRED` מציג `"⌛ החלון חלף"` + `"✏️ עדכון תאריכים"`; במועדף `DATE_PASSED`, הטופס נפתח עם יעד/מחלקה/מושבים בלבד ובחירת חג עתידי. | ‏ציד שפג עובר ל-`EXPIRED` ולא נספר ב-`active_count`; כפתור ממועדף `DATE_PASSED` לא שולח תאריך עבר. |
| 10 | ‏**מכסת 15 צידים פעילים ביצירה ובחידוש** | ‏למשתמש 15 צידים בסטטוס `ACTIVE`+`TRIGGERED`, והוא יוצר ציד 16 או מחדש ציד `PAUSED`. | ‏אוכף `COUNT(*) WHERE status IN ('ACTIVE', 'TRIGGERED') < 15` הן ב-`create_alert()` והן ב-`update_alert()` בעת מעבר `PAUSED → ACTIVE` (`409 alert_limit_reached`). | ‏מציג מונה `"15 / 15 צידים פעילים"` והנחיה להשהות או למחוק ציד לפני הוספה/חידוש. | ‏טסט מאמת `409 alert_limit_reached` גם ביצירה ה-16 וגם ב-`PATCH` להפעלת ציד מושהה כשהמכסה מלאה. |
| 11 | ‏**המשכיות אורח ← Gmail ללא אובדן** | ‏אורח לוחץ `"🎯 הפעל צייד בונוסים"` מדף החיפוש או ממלא טופס ציד ומתחבר עם Google. | ‏הפונקציה `sanitize_return_to` משמרת `/?resume_intent=1`; אם המשתמש אישר מייל לפני ההתחברות, `enable_notifications: true` מופעל אטומטית בחזרה. | ‏מעטפת `fvp_pending_oauth_intent_v2` (תוקף 10 דקות) משחזרת את החיפוש, משלימה את `CREATE_ALERT` (בלי חסימת 409 כש-`notify_email: false`) ופותחת את מסך הצייד. ביטול OAuth משחזר את טיוטת החיפוש. | ‏טסט E2E מאמת שחזור טיוטה בביטול ויצירת ציד אוטומטית לאחר כניסת Gmail. |
| 12 | ‏**דירוג התאמות ותקרת `max_points_per_ticket`** | ‏מספר התאמות חיות בו-זמנית (למשל `ROM` ו-`ATH`), עם `max_points_per_ticket = 30000`. | ‏מדורג לפי: (1) `seat_tier == "2+"` לפני `"1"`, (2) שדה זהה לפני מטרופולין מפוצל, (3) הכי מעט נקודות, (4) תאריך מוקדם. ב-`BOTH_DIRECTIONS` משווה `ob_pts + ib_pts <= max_points_per_ticket`; בחד-כיווני משווה `leg_pts <= max_points_per_ticket`. | ‏ההתאמות הטובות ביותר מופיעות בראש כרטיס הציד (עד 6 מוצגות); תקרת הנקודות מוסברת כסכום הלוך-ושוב. | ‏טיסת הלוך-ושוב `20,000 + 20,000 = 40,000` נדחית כש-`max_points_per_ticket = 30000`; `15,000 + 15,000` מתקבלת. |
| 13 | ‏**משפחה של 3+ (`required_seats >= 3`) ומגבלת `2+`** | ‏משפחה של 4 נוסעים; בטיסה יש `economy_award_seats=2, is_two_plus=1` או שילוב מחלקות (`allow_split_cabin=1`). | ‏מתאים דרך `TWO_PLUS_SINGLE_CABIN` או `SPLIT_CABIN_BONUS` ומסמן `requires_two_plus_verification: true`. | ‏מציג תמיד אזהרת כנות בטופס, בכרטיס ההתאמה ובמייל: `"2+ מושבים (לאימות בצ׳ק-אאוט באל על)"` — לעולם לא טוען ש-4 מושבים מובטחים. | ‏בדיקה מאמתת ש-`requires_two_plus_verification == true` ושתווית האימות מוצגת ב-DOM. |
| 14 | ‏**יציבות קישור הסרה ממיילים קודמים (RFC 8058)** | ‏ציד שולח מייל בשבוע 1 ומייל נוסף בשבוע 2; המשתמש לוחץ על קישור ההסרה מהמייל של שבוע 1. | ‏גוזר טוקן יציב פר-ציד (`HMAC-SHA256(secret, f"{alert_id}:{version}")`) במקום לסובב בכל מייל; `GET` לקריאה בלבד, `POST` משהה מיד ללא התחברות. | ‏דף אישור בעברית RTL נקי עם כפתור השהיה מיידי וברור. | ‏קישור מהמייל הראשון מחזיר `200` ומבצע `PAUSED` גם אחרי שנשלח מייל שני; `GET` אינו משנה `status`. |
| 15 | ‏**החלפת שפה (`עב` ↔ `EN`) ללא מחיקת Badges** | ‏משתמש עם התראות חדשות לוחץ על כפתור השפה `EN` וחוזר ל-`עב`. | ‏ללא תלות שרת (אופציונלי `preferred_locale`). | ‏תווית הכפתור מופרדת לתוך `<span class="desktop-nav-label" data-he="..." data-en="...">`, וה-badge נשאר שלם; `FVP_M6.onLocaleChanged()` מרנדר מחדש את `#m6-dedicated-view`. | ‏בדיקת DOM בדפדפן אמיתי מאמתת ש-`#m6-nav-hunter-badge` נשאר קיים וגלוי אחרי החלפת שפה הלוך-ושוב. |
| 16 | ‏**הערכה פוסט-סנכרון ב-`VacationPlannerTestClient`** | ‏טסט אוטומטי מריץ `POST /api/v1/elal-bonus/sync` ישירות דרך `VacationPlannerTestClient` ללא `run_server()`. | ‏כאשר `self.alert_worker._started` הוא `False`, מריץ `alert_service.evaluate_alerts()` באופן סינכרוני בסיום ה-sync. | ‏לא רלוונטי ל-UI (שקוף למשתמש). | ‏טסט API/E2E משגר `POST /api/v1/elal-bonus/sync` וקורא מיד `GET /api/v1/alerts` ומקבל התאמה חיה ללא תלות בתזמון. |

---

## ‏6. עיצוב ממשק, שפה חזותית ורספונסיביות (`/frontend-design`)

### ‏6.1 עיגון בנושא המוצר (`Grounding in the Subject`)

- ‏**הנושא והעולם החזותי**: **לוח מעקב המראות באור יום — טרמינל 3 נתב״ג (`TLV Terminal 3 Departure Watch Board`)**, כהמשך טבעי ומדויק של שפת כרטיסי העלייה למטוס (`Boarding Pass`) ב-`breezyflights.com`.
- ‏**קהל היעד**: משפחות ונוסעים ישראלים המתכננים חופשות בנקודות אל על — לרוב בין עבודה לילדים, גם מדסקטופ וגם במובייל ביד אחת.
- ‏**התפקיד היחיד של המסך**: לתת ודאות שקטה ומיידית — *"מה אני מחפש, מתי המערכת בדקה לאחרונה את אל על, ומה נפתח עכשיו שאפשר להזמין בלחיצה"*.
- ‏**הימנעות מכוונת מתבניות גנריות**: שפת המסך **דוחה במפורש** את שלוש התבניות הגנריות (רקע שמנת `#F4F1EA` עם סריף וטרקוטה; רקע שחור עם ירוק-חומצי; או עיתון ללא עיגולי פינות), ונצמדת לפלטת אור-היום התעופתית הקיימת של המוצר.

### ‏6.2 פלטת צבעים, אסימוני CSS וטיפוגרפיה תלת-תפקידית

‏כל צבע וגופן נגזר ישירות מאסימוני `frontend/src/styles/app.css` (אפס צבעים זרים):

| ‏תפקיד | ‏אסימון CSS | ‏ערך Hex | ‏שימוש מדויק בצייד הבונוסים ובמועדפים |
|---|---|---|---|
| ‏קנבס הדף | `--canvas-limestone` | `#F2F5F9` | ‏רקע הדף עם שטיפת אור-יום עדינה מלמעלה (`#E7EEF7 → #F2F5F9`). |
| ‏משטח כרטיס | `--surface-boarding` | `#FFFFFF` | ‏כרטיסי ציד, כרטיסי מועדפים מלאים וסרגל דופק הסנכרון. |
| ‏משטח שקוע | `--surface-recessed` | `#E8EEF6` | ‏מגשי פרטים משניים, תגי קריטריונים ומצבים מושהים. |
| ‏דיו ראשי / משני / מעומעם | `--ink-flightdeck` / `--ink-secondary` / `--ink-muted` | `#0B1F3A` / `#364B66` / `#60758F` | ‏כותרות, גוף טקסט וחותמות זמן (ניגודיות `>= 4.5:1`). |
| ‏כחול אל על (פעיל / CTA) | `--azure-elal` (`--azure-tint` / `--azure-border`) | `#1452A6` (`#EAF1FB` / `#B8CFF0`) | ‏כפתורי פעולה ראשיים, מסילת סטטוס `ACTIVE`, וטבעת מיקוד מקלדת. |
| ‏ירוק גשר עלייה (התאמה חיה!) | `--pine-bridge` (`--pine-tint` / `--pine-border`) | `#0C7A60` (`#E7F7F2` / `#8CE0C9`) | ‏מסילת סטטוס `TRIGGERED`, תג התאמות חדשות, נקודת סנכרון טרי וכפתור הזמנה חי. |
| ‏פליז מתמיד (נקודות / תשומת לב) | `--brass-matmid` (`--brass-tint` / `--brass-border`) | `#C67A12` (`#FEF5E7` / `#F3CE8E`) | ‏תגי נקודות, צידים פעילים שקטים, התראת סנכרון מעוכב והבהרת `2+`. |
| ‏אדום סכנה / אזל | `--danger-ink` (`--danger-tint` / `--danger-border`) | `#991B1B` (`#FEF2F2` / `#FECACA`) | ‏סרגל אישור מחיקה מוטמע (`.m6-inline-confirm-bar`) וחותמת `"אזלו מושבי הבונוס"`. |

‏**טיפוגרפיה תלת-תפקידית (עם רצפת קריאות `>= 0.81rem`)**:
1. ‏**תצוגה וכותרות (`--font-display`)**: `"Rubik", "Plus Jakarta Sans", system-ui, sans-serif` (משקלים `600`/`700`/`800`).
2. ‏**גוף ותוויות (`--font-body`)**: `"Heebo", "Inter", system-ui, sans-serif` (משקלים `400`/`500`/`600`/`700`).
3. ‏**טלמטריה ונתונים (`--font-mono`)**: `"JetBrains Mono", "FVP Telemetry Fallback", "Heebo", sans-serif` — **חובה** לשמור על `unicode-range` המדלג על עברית (`U+0590–05FF`) כך שעברית לעולם לא תוצג ב-monospace, ותמיד להצמיד `dir="ltr"`, `unicode-bidi: isolate` ו-`font-variant-numeric: tabular-nums` למספרי טיסה (`LY385`), קודי שדות (`TLV ⇄ FCO`), תאריכים, שעות, כמויות מושבים וכתובות מייל.
- ‏**כלל רצפת גודל גופן**: תגים `>= 0.81rem` (`--fs-tag`), תוויות `>= 0.84rem` (`--fs-label`), גוף `>= 0.88rem` (`--fs-body`); שדות קלט במובייל (`< 768px`) בגודל `16px` למניעת זום אוטומטי ב-iOS Safari.

### ‏6.3 אלמנט חתימה יחיד ואנטומיית כרטיס הציד (`Signature Element & Watch Card`)

‏לפי עקרון האיפוק של `/frontend-design` (*"השקיעו את התעוזה במקום אחד, ושמרו על כל השאר שקט וממושמע"*):
- ‏**אלמנט החתימה היחיד — סרגל דופק הסנכרון (`#m6-sync-pulse-strip`)**: פס טלמטריה אופקי צמוד מתחת לכותרת המסך (`background: var(--surface-boarding)`, `border-inline-start: 4px solid var(--azure-elal)`, `border-radius: var(--radius-md)`), המציג בשורה אחת מאורגנת: (1) נקודת טריות חיה + מועד סנכרון אל על האחרון, (2) סיכום צידים שנבדקו והתאמות שנמצאו, (3) תג ערוץ מייל שקט, ו-(4) כפתור `↻ בדוק עכשיו` עם אנימציית סיבוב עדינה בעת בדיקה. **אפס מספור דקורטיבי (`01 / 02 / 03`) ואפס גרדיאנטים קישוטיים.**
- ‏**אנטומיית כרטיס הציד (`.m6-hunt-card` — 4 רצועות קבועות + מסילת סטטוס `4px` ב-`border-inline-start`)**:
  1. ‏**רצועת כותרת**: שם הציד העברי + תג סטטוס יחיד (`🎉 נמצאו N אפשרויות` / `● עוקב` / `⏸ מושהה` / `⌛ החלון חלף`) + נקודת `חדש` כשיש התאמות שלא נקראו.
  2. ‏**רצועת קריטריונים**: צ׳יפים קריאים בעברית (`📍 רומא, אתונה` · `📅 12/04–28/04 (4–7 לילות)` · `💺 4 מושבים` · `✈️ תיירים` · `⇄ הלוך ושוב` · `✉️ מייל פעיל` או `📱 באתר בלבד`).
  3. ‏**תיבת התאמות חיה (`In-App Match Inbox`)**: נפתחת אוטומטית כש-`live_matches_count > 0` ומציגה טיסות חיות עם מושבים, נקודות ו-4 פעולות (`✈️ להזמנה באל על`, `🔍 צפייה בחיפוש`, `♥ שמירה למועדפים`, `✓ סמן כנקרא`); או שורת מצב רגועה כש-`live_matches_count == 0`.
  4. ‏**סרגל פעולות תחתון**: `↻ בדוק עכשיו` | `✏️ עריכה` | `⏸ השהיה` (או `▶ הפעלה`) | `🗑 מחיקה` (הפותח `.m6-inline-confirm-bar` מוטמע).

### ‏6.4 תהליך ביקורת דו-שלבי לפי `/frontend-design` (`Pass 1 → Critique → Pass 2`)

| ‏ציר עיצובי | ‏טיוטה ראשונה (`Pass 1`) | ‏ביקורת עצמית (`Critique`) | ‏החלטה מתוקנת (`Pass 2` — מחייבת ל-M5) |
|---|---|---|---|
| ‏**מיכל התצוגה** | ‏שדרוג מגירת הצד `.m6-dossier-drawer` לרוחב `680px` עם טאבים. | ‏נראה כמו "תבנית SaaS" צפופה, עדיין חותך את כרטיס העלייה למטוס (הדורש `>= 900px`) ומתנגש ב-`z-index` עם מודלי ההזמנה והשיתוף (`85`/`87`). | ‏מעבר מלא ל-`#m6-dedicated-view` (`max-width: 1120px`, `z-index: auto`) המארח בכבוד את הכרטיס המלא ואת לוח צייד הבונוסים. |
| ‏**כותרת המסך (`Hero`)** | ‏באנר כחול כהה עם 3 כרטיסיות KPI גדולות ("מספר צידים", "מספר התאמות", "מיילים שנשלחו") ומספור `01/02/03`. | ‏גנרי מדי ("מספר גדול + תווית קטנה + גרדיאנט") וגונב גובה מסך יקר במובייל בלי לענות על השאלה האמיתית של הנוסע. | ‏החלפה בשורת פתיחה בת 15 מילים + **אלמנט חתימה יחיד (`Sync Pulse Strip`)** דק ואינפורמטיבי עם כפתור `↻ בדוק עכשיו`. |
| ‏**יצירת ציד** | ‏מודל קופץ רב-שלבי (Wizard בן 3 מסכים) עם 12 שדות פתוחים. | ‏כבד מדי למשתמש שרק רוצה לעקוב אחרי רומא בפסח; יוצר עומס קוגניטיבי. | ‏טופס אינליין מהיר במסך אחד: 5 שדות חיוניים בעברית + מתג מייל לא-חוסם + `<details>` מקופל לאפשרויות מתקדמות. |
| ‏**אינדיקציית סטטוס** | ‏רקע צבעוני מלא לכל כרטיס (ירוק מלא / כחול מלא / אפור מלא). | ‏רועש מדי, פוגע בקריאות הטלמטריה ומרגיש עמוס. | ‏כרטיס לבן נקי (`#FFFFFF`) עם **מסילת סטטוס `4px` בצד ימין (`border-inline-start`)** בלבד ורצועת הדגשה עדינה `--pine-tint` רק בתוך תיבת ההתאמה. |

### ‏6.5 מפת שכבות `z-index` והגנת גריד `1180px–1259px`

‏מפת השכבות המחייבת (מאומתת מול הקוד הקיים, כולל הורדת היעד הנדרשת ב-`M5` ל-`.m6-backdrop`/`.m6-modal`) מבטיחה שמודל ההזמנה (`85`) ומודל השיתוף המובנה בכרטיס (`87`) יופיעו **תמיד מעל** מועדפים וצייד הבונוסים:

| ‏שכבה (`z-index`) | ‏סלקטור | ‏תפקיד וכלל אי-התנגשות |
|---|---|---|
| `auto` (`0`) | `#m6-dedicated-view` | ‏משטח עבודה רחב למועדפים וצייד הבונוסים בזרימת מסמך רגילה. |
| `16`–`36` | ‏טולטיפים בכרטיס (`.kpi-tooltip: 28`, `.stub-weather-card.is-tooltip-open: 34`) ו-`.dest-picker-popover` (`36`) | ‏תמיד מתחת לכותרת הראשית (`40`). |
| `40` | `.app-header` | ‏סרגל עליון דביק (נשאר פעיל ונגיש מעל `#m6-dedicated-view`). |
| `55`–`65` | `#zone-profile` (`60`), `#zone-calendar` (`62`), `.header-auth-popover` (`65`) | ‏מתחת ל-`.mobile-thumb-dock` (`70`). |
| `70` | `.mobile-thumb-dock` | ‏סרגל תחתון קבוע ב-`< 1024px` (שורה אחת, 5 כפתורים). |
| `80` / `85` | `.booking-handoff-backdrop` / `#booking-handoff-modal.is-open` | ‏מודל מדריך הזמנה — **מעל `#m6-dedicated-view` (`auto`) ומעל הסרגל התחתון (`70`)!** |
| `82` / `87` | `.share-plan-backdrop` / `#share-plan-modal.is-open` | ‏מודל שיתוף הכרטיס המובנה — **מעל `#m6-dedicated-view` (`auto`) ומעל הסרגל התחתון (`70`)!** |
| `90` / `95` | `.m6-backdrop` / `.m6-modal` | ‏**שינוי יעד נדרש ב-`M5` (הורדה מהערכים הקיימים `120` / `140` ב-`m6_features.css:425, 655` ב-`632d2f7` וב-`L475, L692–705` בעץ העבודה)**: שמור אך ורק לחלונית הערך הקלה של התחברות אורח (המגירה הישנה ב-`130` **מוסרת במלואה**). |
| `200` | `.m6-toast-root` | ‏הודעות סטטוס צפות (`bottom: calc(var(--mobile-dock-h, 62px) + 16px + env(safe-area-inset-bottom))`). |

‏**חובה ל-M5 — הגנת ספציפיות לרוחב `1180px–1259px`**: ב-`frontend/src/styles/app.css:6217–6252`, חוק מדיה מחזיר את `.proposal-pass-grid` לעמודה אחת בטווח `1180px–1259px` (וגם הופך את גבולות הספח, מסתיר את חריצי ה-`::before`/`::after`, משנה את רדיוסי הפינות ומיישר מחדש את `.stub-score-header` ו-`.stub-strategy-tag` עד לשחזורם ב-`app.css:6314–6352`) בגלל הסיידבר ברוחב `412px` של דף החיפוש. מכיוון שב-`#m6-dedicated-view` **אין סיידבר**, חובה לכלול ב-`m6_features.css` את בלוק השחזור המלא הבא כדי שכרטיסי המועדפים וההתאמות יישארו ב-2 עמודות מלאות ותקינות חזותית בכל רוחב `>= 900px`:

```css
@media (min-width: 900px) {
  #m6-dedicated-view .m6-workspace-shell .proposal-pass-grid {
    grid-template-columns: minmax(0, 1fr) var(--stub-w);
  }

  #m6-dedicated-view .m6-workspace-shell .proposal-pass-stub {
    border-block-start: none;
    border-inline-start: 2px dashed var(--border-strong);
    border-start-start-radius: 0;
    border-end-start-radius: 0;
    border-start-end-radius: calc(var(--radius-lg) - 1px);
    border-end-end-radius: calc(var(--radius-lg) - 1px);
  }

  #m6-dedicated-view .m6-workspace-shell .proposal-pass-stub::before,
  #m6-dedicated-view .m6-workspace-shell .proposal-pass-stub::after {
    display: block;
  }

  #m6-dedicated-view .m6-workspace-shell .proposal-pass-main {
    border-start-start-radius: calc(var(--radius-lg) - 2px);
    border-end-start-radius: calc(var(--radius-lg) - 2px);
    border-start-end-radius: 0;
    border-end-end-radius: 0;
  }

  #m6-dedicated-view .m6-workspace-shell .stub-score-header {
    flex-direction: column;
    align-items: stretch;
  }

  #m6-dedicated-view .m6-workspace-shell .stub-strategy-tag {
    width: 100%;
    text-align: start;
  }
}
```

### ‏6.6 פריסה רספונסיבית ו-Wireframes (`1440×900`, `768×1024`, `390×844`)

#### ‏א. דסקטופ (`1440×900` — `.m6-workspace-shell`, `max-width: 1120px`, ממורכז)

```text
[ #app-header (60px): breezyflights | 📅 לוח חופשות | ♥ מועדפים (2) | 🎯 צייד בונוסים (1) | account@gmail.com | EN ]
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│  [ + ציד בונוסים חדש ]                [ ♥ מועדפים (2) | 🎯 צייד בונוסים (3 · 1 חדש) ]            → חזרה לחיפוש  │
│  בחרו יעדים וחופשה — נבדוק בכל סנכרון של אל על ונתריע כאן (ובמייל) כשייפתחו מושבי בונוס.                         │
├──────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│  [ ↻ בדוק עכשיו ]   ✉️ מייל פעיל (family@gmail.com)  ·  3 צידים פעילים נבדקו  ·  מאגר אל על עודכן היום 06:15 ● ┃│
├──────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│  ┌────────────────────────────────────────────────────────────────────────────────────────────────────────────┃┐ │
│  │  [ חדש ] [ 🎉 נמצאו 2 אפשרויות ]                                               פסח 2027 · רומא, אתונה      ┃│ │
│  │  ✉️ מייל פעיל · ⇄ הלוך ושוב · ✈️ תיירים · 💺 4 מושבים · 📅 12/04–28/04 (4–7 לילות) · 📍 רומא, אתונה        ┃│ │
│  │  ┌──────────────────────────────────────────────────────────────────────────────────────────────────────┐  ┃│ │
│  │  │  רומא (TLV ⇄ FCO) · 14/04–19/04 (5 לילות) · LY385 / LY386 · 2+ מושבים (לאימות בצ׳ק-אאוט) · 22,500 נק׳ │  ┃│ │
│  │  │  [ ✈️ להזמנה באל על ]   [ 🔍 צפייה בחיפוש ]   [ ♥ שמירה למועדפים ]                                   │  ┃│ │
│  │  └──────────────────────────────────────────────────────────────────────────────────────────────────────┘  ┃│ │
│  │  [ 🗑 מחיקה ]  [ ⏸ השהיה ]  [ ✏️ עריכה ]  [ ↻ בדוק עכשיו ]                                  [ ✓ סמן כנקרא ] ┃│ │
│  └────────────────────────────────────────────────────────────────────────────────────────────────────────────┃┘ │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

‏**תצוגת המועדפים בדסקטופ (`1440×900`)**:
```text
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│  [ ↻ רענן זמינות חיה ]  מעודכן לסנכרון 06:15      [ ♥ מועדפים (2) | 🎯 צייד בונוסים (3) ]         → חזרה לחיפוש  │
├──────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│  הצעות זמינות להזמנה (1)                                                                                         │
│  ┌──────────────────────────────┬─────────────────────────────────────────────────────────────────────────────┐  │
│  │  ספח הכרטיס (286px)          ┆  גוף הכרטיס המלא (זהה לחיפוש — renderProposalCardHtml)                      │  │
│  │  ⭐ 89.4/100 · מזג אוויר     ┆  [ ♥ הסרה ] [ ⓘ מדריך ] [ 📤 שתף ]                🏛️ רומא (TLV ⇄ FCO)      │  │
│  │  💼 2 ימי עבודה · 🏫 0 בי״ס  ┆  סרגל מסלול · קופוני הלוך/חזור חיים · החל מ-22,500 נק׳ · [שינוי בסנכרון]   │  │
│  │  [ ✈️ להזמנת טיסת אל על ]    ┆  🏷️ הערה אישית: [ שומרים לארוחת ליל הסדר אצל סבא... ]                       │  │
│  └──────────────────────────────┴─────────────────────────────────────────────────────────────────────────────┘  │
│  הצעות שאינן זמינות עוד (1)                                                                                      │
│  ┌────────────────────────────────────────────────────────────────────────────────────────────────────────────┐  │
│  │  [ 🗑 הסרה ]  [ 🎯 הפעל צייד בונוסים ליעד זה ]      [ אזלו מושבי הבונוס ] · אתונה · 15/04–20/04 (ללא הזמנה) │  │
│  └────────────────────────────────────────────────────────────────────────────────────────────────────────────┘  │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

#### ‏ב. טאבלט (`768×1024` — `padding: 16px 20px calc(var(--mobile-dock-h) + 28px)`)

- ‏סרגל `.desktop-zone-nav` מוסתר; `.mobile-thumb-dock` עוגן בתחתית (שורה אחת של 5 כפתורים ברוחב ~`148px` כל אחד).
- ‏סרגל דופק הסנכרון גולש בצורה מאוזנת ל-2 שורות ללא גלילה אופקית (`scrollWidth <= 768`).
- ‏טופס היצירה משתמש בגריד בן 2 עמודות (תאריכים / מושבים+מחלקות) ורוחב מלא לבורר היעדים העברי.
- ‏כרטיסי המועדפים וההתאמות נערמים לעמודה אחת (מתחת ל-`900px`) עם ספח נקי מתחת לגוף הכרטיס.

```text
[ #app-header (58px): breezyflights                                                    account@gmail.com | EN ]
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│  [ + ציד חדש ]                      [ ♥ מועדפים (2) | 🎯 צייד בונוסים (3) ]                  → חזרה לחיפוש  │
│  [ ↻ בדוק עכשיו ]  ·  ✉️ מייל פעיל  ·  3 צידים נבדקו  ·  סנכרון אל על: היום 06:15 ●                        ┃│
│  ┌────────────────────────────────────────────────────────────────────────────────────────────────────────┃┐ │
│  │  [ 🎉 נמצאו 2 אפשרויות ]                                                       פסח 2027 · רומא, אתונה  ┃│ │
│  │  רומא (TLV ⇄ FCO) · 14/04–19/04 · 2+ מושבים · 22,500 נק׳ · [ ✈️ להזמנה ] [ 🔍 בחיפוש ] [ ♥ למועדפים ]  ┃│ │
│  │  [ 🗑 מחיקה ] [ ⏸ השהיה ] [ ✏️ עריכה ] [ ↻ בדוק עכשיו ]                                 [ ✓ סמן כנקרא ] ┃│ │
│  └────────────────────────────────────────────────────────────────────────────────────────────────────────┃┘ │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
[ 🔍 חיפוש        | 👥 הרכב טסים     | ✈️ חלופות        | 📅 חופשות        | 🎯 שמורים וצייד (1) ] (1 row!)
```

#### ‏ג. מובייל (`390×844` — `padding: 12px 12px calc(var(--mobile-dock-h) + 28px + env(safe-area-inset-bottom))`)

- ‏עמודה אחת קפדנית, אפס גלילה אופקית (`scrollWidth <= 390`), כל מטרות המגע `>= 44px`, כל שדות הקלט `16px`.
- ‏סרגל ניווט תחתון `.mobile-thumb-dock` בן 5 כפתורים בשורה אחת (יעד עיצובי `height <= 64px`, תקרת אימות CDP אוטומטית `<= 68px` כולל גבול ועיגול), עם מרווח תחתון של `>= 24px` מעל הכרטיס האחרון.
- ‏בורר היעדים העברי נפתח בגובה `max-height: 55vh` עם כפתור דביק `"✓ סיום בחירה"`.
- ‏סרגל אישור המחיקה המוטמע נערם בעמודה (`flex-direction: column`) ברוחב `< 480px` עם כפתורים ברוחב מלא.

```text
[ #app-header (56px): breezyflights          חשבון | EN ]
┌───────────────────────────────────────────────────────┐
│  [ + ציד חדש ]                       → חזרה לחיפוש    │
│  [    ♥ מועדפים (2)    |  🎯 צייד בונוסים (3 · 1)   ] │
│  ───────────────────────────────────────────────────  │
│  מאגר אל על עודכן היום 06:15 · 3 צידים נבדקו ●      ┃│
│  [          ↻ בדוק עכשיו מול המלאי הקיים          ]  ┃│
│  ┌─────────────────────────────────────────────────┃┐ │
│  │  פסח 2027 · רומא, אתונה                         ┃│ │
│  │  [ 🎉 נמצאו 2 אפשרויות ]  [ חדש ]               ┃│ │
│  │  📍 רומא, אתונה · 📅 12–28/04 · 💺 4 · ✈️ תיירים┃│ │
│  │  ┌───────────────────────────────────────────┐  ┃│ │
│  │  │ רומא (TLV ⇄ FCO) · 14/04–19/04 (5 לילות)  │  ┃│ │
│  │  │ LY385/LY386 · 2+ מושבים · 22,500 נק׳      │  ┃│ │
│  │  │ [      ✈️ להזמנה באל על      ]            │  ┃│ │
│  │  │ [ 🔍 בחיפוש ]   [ ♥ למועדפים ]            │  ┃│ │
│  │  └───────────────────────────────────────────┘  ┃│ │
│  │  [ ✓ סמן כנקרא ]  [ ↻ בדוק ]  [ ✏️ עריכה ]      ┃│ │
│  │  [ ⏸ השהיה ]      [ 🗑 מחיקה ]                  ┃│ │
│  └─────────────────────────────────────────────────┃┘ │
└───────────────────────────────────────────────────────┘
[ 🔍 חיפוש | 👥 הרכב טסים | ✈️ חלופות | 📅 חופשות | 🎯 שמורים וצייד ]
```

### ‏6.7 טבלת מיקרו-קופי בעברית (`Active Voice`, אפס ז׳רגון טכני)

‏כל מילה בממשק נכתבת מהצד של המטייל ובקול פעיל ועקבי (לעולם לא `IATA`, `RBD`, `webhook`, `cron`, `fingerprint`, `SQLite` או `409`):

| ‏הקשר / רכיב | ‏כיתוב כפתור / כותרת | ‏הודעת טוסט / משוב תואם |
|---|---|---|
| ‏יצירת ציד (עם התאמה מיידית) | ‏🎯 הפעל צייד בונוסים | ‏"🎉 הציד הופעל וכבר נמצאו N אפשרויות זמינות!" |
| ‏יצירת ציד (ללא התאמה עדיין) | ‏🎯 הפעל צייד בונוסים | ‏"הציד הופעל ונבדק מול המלאי — נעדכן בסנכרון הבא." |
| ‏שמירת עריכה | ‏שמירת שינויים | ‏"השינויים נשמרו והציד נבדק מחדש מול המלאי." |
| ‏בדיקה יזומה | ‏↻ בדוק עכשיו | ‏"הבדיקה הושלמה מול סנכרון אל על האחרון." |
| ‏השהיית ציד | ‏⏸ השהיה | ‏"הציד הושהה — ניתן להפעיל מחדש בכל עת." |
| ‏הפעלה מחדש | ‏▶ הפעלה מחדש | ‏"הציד הופעל מחדש ונבדק מול המלאי החי." |
| ‏מחיקת ציד | ‏🗑 מחיקה ← כן, מחק | ‏"הציד נמחק." |
| ‏סימון כנקרא | ‏✓ סמן כנקרא | ‏"סומן כנקרא — נמשיך לעדכן אם ייפתחו מושבים חדשים." |
| ‏ציד כפול (`409`) | — | ‏"ציד זהה כבר פעיל אצלך — סימנו אותו ברשימה." |
| ‏מכסת 15 צידים (`409`) | — | ‏"הגעת למכסה של 15 צידים פעילים. השהו או מחקו ציד כדי להוסיף חדש." |
| ‏גילוי נאות `2+` (`>= 3` מושבים) | ‏תג "2+ מושבים (לאימות בצ׳ק-אאוט)" | ‏"מחשבון אל על מציג עד 2+ מושבים; ודאו באתר אל על שיש מקום לכל הנוסעים." |

### ‏6.8 מטריצת מצבים אינטראקטיביים ורשימת תיוג RTL / BiDi / נגישות

| ‏רכיב | ‏ברירת מחדל | ‏ריחוף (`hover`) | ‏מיקוד מקלדת (`focus-visible`) | ‏טעינה / פעיל | ‏מושבת (`disabled`) |
|---|---|---|---|---|---|
| ‏כפתור פעולה ראשי (`--azure-elal`) | ‏רקע `#1452A6`, טקסט `#FFFFFF` | ‏רקע `#0E3D7E` + הרמה עדינה `1px` | `outline: 2px solid #1452A6; outline-offset: 2px` | ‏ספינר מוטמע + `"בודק..."` | `opacity: 0.55`, `cursor: not-allowed` |
| ‏כרטיס ציד (`.m6-hunt-card`) | ‏רקע `#FFFFFF`, מסילה `4px` סמנטית | `--shadow-hover` | ‏מסגרת מודגשת | ‏הדגשת גלילה (`2s`) בציד חדש/כפול | ‏במצב `PAUSED`: `opacity: 0.86`, גבול מקווקו |
| ‏צ׳יפ יעד בבורר (`.dest-chip`) | ‏רקע `--azure-tint`, גבול `--azure-border` | ‏הדגשת כפתור `×` | ‏טבעת מיקוד ברורה | ‏נבחר (`aria-pressed="true"`) | ‏כשנבחרו 5 יעדים: יתר השורות מושבתות עם הסבר `"מקסימום 5 יעדים"` |

‏**רשימת תיוג RTL, BiDi ונגישות (חובה לאימות ב-M5 ו-M6)**:
- [ ] ‏שימוש בלעדי במאפיינים לוגיים (`border-inline-start`, `padding-inline`, `margin-inline`, `inset-inline-start/end`) — אפס `border-left`/`right` קשיחים למסילות סטטוס או badges.
- [ ] ‏בידוד BiDi מלא (`dir="ltr"`, `unicode-bidi: isolate`, `tabular-nums`) לכל קוד שדה תעופה, מספר טיסה, תאריך, שעה, סכום נקודות וכתובת Gmail.
- [ ] ‏כיבוד `@media (prefers-reduced-motion: reduce)` — כיבוי כל אנימציות הדופק/הסיבוב/הגלילה.
- [ ] ‏מטרות מגע `>= 44×44px` בכל כפתור וצ׳קבוקס במובייל (`<= 768px`) וגודל גופן `>= 16px` בשדות קלט במובייל.
- [ ] ‏ניגודיות צבע `>= 4.5:1` לכל טקסט ותג, נגישות מקלדת מלאה (`Tab`, `Enter`, `Escape` לסגירת פופאובר בורר היעדים), ו-`aria-live="polite"` ל-`#m6-toast-root`.

---

## ‏7. רובריקת הערכת שופט עצמאי (`Agent-as-Judge UI/UX Evaluation Rubric`)

### ‏7.1 סף מעבר וכללי ניקוד

‏באבן דרך `M6` יבצע סוכן שופט עצמאי (`Agent-as-Judge`) ביקורת חיה על הממשק הרץ בדפדפן Chrome אמיתי (`headless Chrome CDP`) על פני כל 3 הגדלים: **דסקטופ (`1440×900`)**, **טאבלט (`768×1024`)** ו**מובייל (`390×844`)** — עבור **צייד הבונוסים** ועבור **המועדפים** כאחד.

- ‏**סולם הניקוד**: `1` (כישלון) עד `5` (מופתי) לכל אחד מ-7 הממדים.
- ‏**תנאי מעבר מחייבים (ALL MUST PASS)**:
  1. ‏**ממוצע כולל `>= 4.3 / 5.0`** (לפחות `30.1 / 35` נקודות).
  2. ‏**אף ממד בודד אינו מקבל ציון נמוך מ-`4`** (`min(R1..R7) >= 4`).
  3. ‏**אפס טריגרים לפסילה אוטומטית (`0 Hard-Fail Triggers`)**.

### ‏7.2 רובריקת 7 הממדים (`1–5`)

| ‏ממד | ‏שם הממד והיקפו | ‏ציון `5` (מופתי) | ‏ציון `4` (עובר — טוב מאוד) | ‏ציון `3` (בינוני — נכשל!) | ‏טריגר פסילה אוטומטית (`Hard-Fail` — תקרת ציון `2`) |
|---|---|---|---|---|---|
| `R1` | ‏**בהירות למשתמש חדש ללא הסבר חיצוני** *(צייד הבונוסים)* | ‏משתמש חדש מבין בתוך 5 שניות מהו צייד הבונוסים, במה הוא שונה ממועדפים, איך הוא קשור לסנכרון אל על, ומה אומר כל סטטוס — בשפה עברית נקייה וללא שום ז׳רגון. | ‏הזרימה והייעוד ברורים מיד; מיקרו-קופי משני אחד ניתן לליטוש קל ללא פגיעה בהבנה. | ‏נדרשת קריאה חוזרת כדי להבין את הקשר לסנכרון או את ההבדל בין מייל למעקב באתר. | ‏כל שדה IATA גולמי (`"ROM, ATH"`), `<input>` ללא תווית, שארית `"(בקרוב)"` ב-`#auth-notif-label-short`, או ז׳רגון מערכת (`rbddataclients`, `fingerprint`, `409`). |
| `R2` | ‏**ארגונומיית זרימה מקצה לקצה ושקיפות סנכרון** *(צייד הבונוסים)* | ‏יצירה ב-1 קליק מחיפוש (0 תוצאות ותוצאות קיימות) וממועדף שאזל, בורר יעדים עברי, בדיקה מיידית ביצירה, `Sync Pulse Strip` חי, `↻ בדוק עכשיו`, תיבת התאמות פנימית, עריכה מלאה, השהיה/חידוש ומחיקה עם אישור מוטמע — הכול זורם חלק. | ‏כל הפעולות עובדות במלואן וברורות; חיכוך מזערי לא-חוסם במעבר משני אחד. | ‏הטופס העצמאי עובד אך מילוי-מראש מהחיפוש חלקי או שעריכה/בדיקה דורשות צעדים מיותרים. | ‏היעדר הצגת התאמות חיות בתוך האפליקציה אחרי סנכרון; מחיקה בלחיצה אחת או `window.confirm()`; אובדן טיוטה בכניסת Gmail; חסימת `notify_email: false` עם `409`. |
| `R3` | ‏**כנות נתונים חיים והגנה מפני מידע ישן** *(מועדפים + צייד הבונוסים)* | ‏המועדפים מציגים את **הכרטיס המלא הזהה לחיפוש** (הזמנה ישירה + `📤 שתף` מובנה) עם מושבים/נקודות חיים ותג שינוי מסנכרון; פריטים שאזלו/חלפו מופרדים בבירור ללא כפתור הזמנה ועם CTA לצייד; צייד ל-3+ מציג אזהרת `2+` כנה. | ‏הנתונים החיים מדויקים והפרדת הלא-זמין ברורה; דלתת השינוי או תווית `2+` ניתנים להדגשה מעט טובה יותר. | ‏הנתונים מתעדכנים אך ההבחנה הוויזואלית בין זמין ללא-זמין חלשה מדי. | ‏מועדף שאזל/חלף המציג עדיין כפתור הזמנה (`a.btn-elal-book`) או מושבים ירוקים; כרטיסון מקוצר במקום כרטיס החיפוש המלא; שארית Compare Matrix או `/share/<token>`. |
| `R4` | ‏**אומנות חזותית ולכידות `/frontend-design`** *(מועדפים + צייד הבונוסים)* | ‏שייך באופן מובהק ל-`breezyflights` (`TLV Terminal 3 Daylight`: `#F2F5F9`/`#FFFFFF`/`#0B1F3A`/`#1452A6`/`#C67A12`/`#0C7A60`, Rubik/Heebo/JetBrains Mono); `Sync Pulse Strip` מתפקד כאלמנט חתימה יחיד ומאופק; מסילות `4px` סמנטיות; נשימה וניקיון ברמת סטודיו. | ‏אסתטיקה עקבית ונקייה התואמת את פלטת המוצר; איזון ריווחים משני ניתן לשיפור קל. | ‏עיצוב תקין אך קופסתי/גנרי או עמוס בהדגשות מתחרות. | ‏חריגה גסה מהפלטה, ניגודיות `< 4.5:1`, עברית ב-monospace, מספור `01/02/03` קישוטי, או שאריות `.insights-*` / שגיאת עיצוב ב-`/admin/analytics`. |
| `R5` | ‏**דיוק עברית RTL ו-BiDi** *(מועדפים + צייד הבונוסים)* | ‏עברית ישראלית טבעית; מסילות וריווח לוגיים (`border-inline-start` בימין); כל תאריך, מספר טיסה (`LY385`), צמד שדות (`TLV ⇄ FCO`), מספר מושבים ומייל מבודדים ב-`dir="ltr"` + `tabular-nums`; החלפת `EN`/`עב` שומרת על כל ה-badges. | ‏יישור RTL ו-BiDi נקיים לחלוטין עם ניסוח משני אחד הניתן לחידוד. | ‏סימן פיסוק או רווח לא מדויק בשורה משנית אחת ללא שבירת פריסה. | ‏טקסט עברי מיושר לשמאל (`LTR`), תאריכים/מספרי טיסה הפוכים ב-RTL, או badge שנמחק לאחר לחיצה על `EN`/`עב`. |
| `R6` | ‏**שלמות רספונסיבית ב-3 גדלי מסך (`1440×900`, `768×1024`, `390×844`)** *(מועדפים + צייד הבונוסים)* | ‏אפס גלילה אופקית (`scrollWidth <= clientWidth`) בכל 3 הגדלים; `.mobile-thumb-dock` בן 5 כפתורים ב**שורה אחת** (יעד עיצובי `<= 64px`, תקרת אימות CDP `height <= 68px`) ב-`390×844` וב-`768×1024`; כרטיס 2-עמודות מלא ב-`1440×900` (וגם ב-`1180–1259px`); `#share-plan-modal` ו-`#booking-handoff-modal` מעל `#m6-dedicated-view`; מטרות מגע `>= 44px` ומרווח `>= 24px` מעל הדוק. | ‏אפס חפיפות, אפס חיתוכים ואפס גלילה אופקית; צפיפות אנכית קלה בטאבלט בלבד. | ‏תחושה צפופה באחד המסכים או כפתור משני גבולי, אך ללא חפיפה או חיתוך. | ‏גלילה אופקית (`scrollWidth > clientWidth`) בכל גודל שהוא; `.mobile-thumb-dock` גולש ל-2 שורות; מודל מוסתר מאחורי שכבה אחרת (`z-index`); טקסט/כפתור חתוך או חופף. |
| `R7` | ‏**מצבי ריקון, שגיאה וקצה כהכוונה** *(מועדפים + צייד הבונוסים)* | ‏מצב אורח, 0 מועדפים, 0 צידים, 0 התאמות עדיין, כפילות `409`, תקרת 15 צידים, חלון שפג, ו-SMTP לא מוגדר — כל אחד מסביר במדויק מה קרה ומציע פעולת המשך ישירה. | ‏כל המצבים המרכזיים מטופלים בהכוונה ברורה; נוסח אחד מעט כללי. | ‏אין קריסות אך מצב ריקון אחד מציג הודעה סתמית ללא כפתור המשך. | ‏שגיאות קונסול JS (`window.__fvpJsErrors.length > 0`), מסך לבן, הודעת JSON/stack-trace גולמית, או מסך ריק ללא הנעה לפעולה. |

### ‏7.3 טריגרים לפסילה אוטומטית (`Hard-Fail Triggers`)

‏קיומו של **אפילו אחד** מהממצאים הבאים בביקורת `M6` גורר **פסילה מיידית** ודרישת תיקון לפני מסירה:

1. ‏שדה קלט גולמי לקודי IATA (`"ROM, ATH"`) או שדה `<input>` ללא `<label>` בצייד הבונוסים.
2. ‏הופעת הטקסט `"(בקרוב)"` ב-`#auth-notif-label-short`.
3. ‏היעדר תיבת התאמות חיות בתוך האפליקציה לאחר סנכרון (או הצגת התאמות שאזלו כזמינות).
4. ‏כרטיס מועדף שמוצג ככרטיסון מקוצר במקום הכרטיס המלא הזהה לחיפוש, או מועדף `SOLD_OUT`/`DATE_PASSED` שעדיין מכיל כפתור הזמנה פעיל (`a.btn-elal-book`).
5. ‏שארית כלשהי של לוח התובנות (`/insights`, `#btn-open-insights`, `#btn-mobile-dock-insights`), Compare Matrix או `/share/<token>`.
6. ‏גלילה אופקית (`scrollWidth > clientWidth`), שבירת `.mobile-thumb-dock` ל-2 שורות, או הסתרה של `#share-plan-modal` / `#booking-handoff-modal` מאחורי שכבת ה-UI.
7. ‏מחיקה בלחיצה אחת ללא אישור מוטמע, שימוש ב-`window.confirm()`, או היעלמות badge ניווט לאחר החלפת שפה `EN`/`עב`.
8. ‏שגיאת JavaScript בלתי-מטופלת בקונסול הדפדפן (`console.error` / `pageerror`).

### ‏7.4 פרוטוקול אימות `M6` בדפדפן אמיתי (`Headless Chrome CDP`)

‏השופט העצמאי ב-`M6` מריץ שרת חי (`VacationPlannerTestClient` / `ThreadingHTTPServer`) עם `/usr/bin/google-chrome --headless=new` דרך CDP ומבצע את הבדיקות והצילומים הבאים בכל אחד מ-3 הגדלים (`1440×900`, `768×1024`, `390×844`):

1. ‏**צילומי מסך ובדיקת DOM — צייד הבונוסים**:
   - ‏מצב אורח (ללא התחברות) + בדיקת שורת הפתיחה (`15` מילים בדיוק) וזרימת כניסת Gmail.
   - ‏משתמש מחובר עם 0 צידים (טופס יצירה עברי פתוח + בורר יעדים עברי + `Sync Pulse Strip`).
   - ‏יצירת ציד עם `required_seats = 4` (אימות הערת `2+`) ו-`notify_email: false` (אימות `201` ללא `409`).
   - ‏מצב לאחר `POST /api/v1/elal-bonus/sync` עם התאמה חיה (`TRIGGERED` + תיבת התאמות פתוחה + badge ירוק בניווט) ומצב לאחר `reconcile_slices` ריק (חזרה ל-`ACTIVE` וניקוי ההתאמה).
   - ‏פתיחת אישור מחיקה מוטמע (`.m6-inline-confirm-bar`), עריכת ציד, ולחיצה על `EN` ← `עב` (אימות שימור badges).
2. ‏**צילומי מסך ובדיקת DOM — מועדפים חיים**:
   - ‏מועדף זמין בכרטיס המלא הזהה לחיפוש + פתיחת `#share-plan-modal` (`z-index: 87`) ו-`#booking-handoff-modal` (`z-index: 85`) ואימות שהם גלויים לחלוטין בחזית (`elementFromPoint` בתוך המודל).
   - ‏מועדף שהשתנו בו מושבים/נקודות אחרי סנכרון (אימות תג דלתא ונתונים חיים מעודכנים).
   - ‏מועדף `SOLD_OUT` במדור הלא-זמין (אימות `0` כפתורי `a.btn-elal-book` וקיום כפתור `"🎯 הפעל צייד בונוסים ליעד זה"`).
3. ‏**בדיקות גאומטריה אוטומטיות ב-DOM בכל 3 הגדלים**:
   - ‏בדיקת אי-גלילה אופקית: `document.documentElement.scrollWidth <= window.innerWidth`
   - ‏ב-`390×844` וב-`768×1024`: `document.querySelector('#mobile-thumb-dock').getBoundingClientRect().height <= 68` (תקרת אימות אוטומטית כולל גבול ועיגול מעל יעד העיצוב `<= 64px`) וכל 5 הכפתורים חולקים את אותו `top` (שורה אחת).
   - ‏בדיקת קונסול נקי (אפס שגיאות JS): `window.__fvpJsErrors.length === 0`
