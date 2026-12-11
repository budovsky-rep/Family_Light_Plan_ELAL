‏# מדריך סנכרון אוטומטי מלא על Nvidia Shield TV Pro

‏מדריך זה מסביר כיצד להגדיר את ה־`Nvidia Shield TV Pro` הביתי כך שיריץ אוטומטית את **כל שלושת הסנכרונים** של אל על אל `BreezyFlights`, ללא צורך בהרצה ידנית מהטלפון:
1. ‏**מחירי כרטיסי בונוס (מחירון הנקודות הרבעוני)** — `awardtickets`
2. ‏**מבצע יום שלישי (`50%` בנקודות)** — `weeklypoints`
3. ‏**זמינות כרטיסי בונוס (כל השנה המלאה, `350` יום · `3` מחלקות)** — `rbddataclients`

‏הסנכרון רץ מתוך דפדפן **`Firefox for Android`** על כתובת ה־`IP` הביתית שלך, באמצעות הסקריפט `ios_safari_userscript/elal_bonus_sync.user.js` (גרסה `2.7.0` ומעלה) ותזמון ב־**`MacroDroid`**.

---

‏## כתובות ההפעלה האוטומטית (`#autosync=`)

‏הסקריפט תומך גם בהרצה משורשרת של כל שלושת הסנכרונים בכתובת אחת, וגם בהרצה נפרדת של כל אחד מהם (באמצעות **`#autosync=`** ולא `?autosync=`, כיוון שהשרת של אל על חוסם פרמטרי `?` לא מוכרים, בעוד שמקטע `#` לעולם אינו נשלח לשרת אלא נקרא מקומית בלבד בדפדפן):

| ‏מצב | ‏כתובת URL | ‏מה קורה בפועל |
| :--- | :--- | :--- |
| ‏**שרשרת מלאה (3 ב־1, שנה מלאה)** | `https://www.elal.com/heb/frequentflyer/awardtickets#autosync=suite` | ‏שלב 1: מחירון נקודות (~`5` שנ') ← שלב 2: מבצע יום שלישי (~`6` שנ') ← שלב 3: זמינות כרטיסי בונוס לשנה מלאה (~`28` דק') |
| ‏**שרשרת מלאה (3 ב־1, חגים בלבד)** | `https://www.elal.com/heb/frequentflyer/awardtickets#autosync=suite_holidays` | ‏זהה לשרשרת המלאה, אך בשלב 3 סורק רק את `16` חלונות החגים והחופשות (~`17` דק') |
| ‏**מחירון נקודות בלבד** | `https://www.elal.com/heb/frequentflyer/awardtickets#autosync=1` | ‏שואב ומסנכרן את מחירון הנקודות הרשמי של אל על בלבד |
| ‏**מבצע יום שלישי בלבד** | `https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points#autosync=1` | ‏סורק ומסנכרן את מבצע יום שלישי בלבד (אם פורסם) |
| ‏**זמינות שנה מלאה בלבד** | `https://www.elal.com/rbddataclients/#autosync=all` | ‏מריץ סנכרון זמינות לשנה מלאה (`25` חלונות) בלבד |
| ‏**זמינות חגים בלבד** | `https://www.elal.com/rbddataclients/#autosync=holidays` | ‏מריץ סנכרון זמינות לחגים בלבד (`16` חלונות) |

> [!TIP]
> ‏במצב השרשרת (`suite`), מחירון הנקודות ומבצע יום שלישי רצים **ראשונים** (סה"כ כ־`15` שניות), כך שגם אם סריקת הזמינות הארוכה נתקלת בשגיאה זמנית בהמשך, שני הסנכרונים הראשונים כבר נשמרו בהצלחה בשרת.

---

‏## שלב 1: הגדרות `HDMI-CEC` ושינה ב־`Shield TV Pro` (חשוב מאוד!)

‏לפני שמתקינים אפליקציות, יש לוודא שה־`Shield` לא נרדם כשמכבים את הטלוויזיה — ושהוא **לא מדליק את הטלוויזיה בסלון** באמצע הלילה כשהתזמון מתחיל:

1. ‏היכנס ב־`Shield` אל **`Settings`** ← **`Device Preferences`** ← **`Display & Sound`** ← **`Power control`**:
   - ‏**כבה** את **`Turn on TV when SHIELD wakes`** (מונע מהטלוויזיה להידלק ב־`03:30` לפנות בוקר).
   - ‏**כבה** את **`Sleep SHIELD when TV powers off`** ו־**`Sleep SHIELD when TV input changes`** (מאפשר ל־`Shield` להמשיך לעבוד ברקע גם כשהטלוויזיה כבויה).
2. ‏היכנס אל **`Settings`** ← **`Device Preferences`** ← **`Screen saver`**:
   - ‏הגדר את **`Put device to sleep`** ל־**`Never`**.

---

‏## שלב 2: התקנת `Firefox for Android` ותוסף `Violentmonkey`

> [!NOTE]
> ‏לנוחות ההגדרה החד־פעמית, מומלץ להשתמש באפליקציית **`NVIDIA SHIELD TV`** בטלפון (במצב `Trackpad` / עכבר ומקלדת), או לחבר עכבר `USB` רגיל לאחד משקעי ה־`USB` של ה־`Shield Pro`.

1. ‏התקן מהחנות הרשמית (`Google Play`) על ה־`Shield` את האפליקציה **`Send Files to TV`** (או **`Downloader by AFTVnews`**) כדי להעביר קובצי `APK`.
2. ‏הורד את קובץ ה־`APK` הרשמי של **`Firefox for Android`** בגרסת **`arm64-v8a`** (מ־`APKMirror` או מהאתר של `Mozilla`) והתקן אותו על ה־`Shield`.
   - ‏אם `Android TV` מבקש אישור התקנה ממקורות לא ידועים (`Install unknown apps`), אשר עבור `Send Files to TV` / `Downloader`.
3. ‏פתח את **`Firefox`** על ה־`Shield`, לחץ על תפריט שלוש הנקודות (`⋮`) ← **`Extensions`** ← חפש והתקן את **`Violentmonkey`**.

---

‏## שלב 3: התקנת סקריפט הסנכרון ב־`Violentmonkey`

1. ‏בתוך `Firefox` על ה־`Shield`, פתח את התפריט (`⋮`) ← **`Extensions`** ← **`Violentmonkey`**.
2. ‏לחץ על סמל הפלוס (**`+`**) ובחר **`Install from URL`**.
3. ‏הדבק את קישור ה־`Raw` של הסקריפט מתוך GitHub (לאחר שהעדכון נדחף ל־`main`):
   ```text
   https://raw.githubusercontent.com/budovsky-rep/Family_Light_Plan_ELAL/main/ios_safari_userscript/elal_bonus_sync.user.js
   ```
4. ‏ודא שמוצגת גרסה **`2.7.0`** (או חדשה יותר) ולחץ **`Confirm installation`**.
5. ‏**בדיקה חד־פעמית:** פתח ב־`Firefox` את הכתובת:
   ```text
   https://www.elal.com/heb/frequentflyer/awardtickets#autosync=suite
   ```
   - ‏ודא שתוך `3` שניות מופיע סנכרון מחירון הנקודות, לאחר מכן הדפדפן עובר אוטומטית לעמוד מבצע יום שלישי, ולאחר מכן עובר ל־`rbddataclients` ומתחיל סריקת זמינות.
   - ‏לאחר שווידאת שהמעבר עובד והחלון הראשון מסתנכרן, אפשר לעצור את הבדיקה הידנית.

---

‏## שלב 4: תזמון אוטומטי ב־`MacroDroid`

1. ‏הורד והתקן את **`MacroDroid`** (קובץ `APK` דרך `Send Files to TV` / `Downloader`).
2. ‏היכנס ב־`Shield` אל **`Settings`** ← **`Apps`** ← **`Special app access`**:
   - ‏תחת **`Energy optimization`**: **כבה** אופטימיזציית סוללה עבור **`MacroDroid`** ועבור **`Firefox`**.
   - ‏תחת **`Display over other apps`** (חובה ב־`Android 11` כדי ש־`MacroDroid` יוכל לפתוח את `Firefox` מהרקע בזמן שהתזמון מופעל): **אפשר (`Allow`)** עבור **`MacroDroid`**.
3. ‏צור ב־`MacroDroid` את שני המקרואים הבאים:

‏### מקרו 1: סנכרון לילי מלא של כל 3 המקורות (כל לילה ב־`03:30`)
- ‏**שם המקרו:** `El Al Nightly Full Sync`
- ‏**Trigger (טריגר):** `Date/Time` ← `Day/Time Trigger` ← סמן את כל ימי השבוע, שעה **`03:30`**.
- ‏**Actions (פעולות, לפי הסדר):**
  1. ‏`Device Actions` ← `Keep Device Awake` ← בחר `Keep Screen On` (או `Until Disabled`).
  2. ‏`Applications` ← `Open Website` ← הדבק:
     ```text
     https://www.elal.com/heb/frequentflyer/awardtickets#autosync=suite
     ```
     ‏ובחר לפתוח באמצעות **`Firefox`**.
  3. ‏`MacroDroid Specific` ← `Wait Before Next Action` ← **`40` דקות** (מספיק לסנכרון שנה מלאה של ~`28` דקות כולל מרווח ביטחון).
  4. ‏`Device Actions` ← `Home Screen` (מחזיר את ה־`Shield` למסך הבית כך ש־`Firefox` לא יישאר פתוח על המסך בבוקר).
  5. ‏`Device Actions` ← `Keep Device Awake` ← **`Disable`**.

‏### מקרו 2 (מומלץ): לכידה מהירה של מבצע יום שלישי בבוקר (ימי שלישי ב־`11:00`)
‏מכיוון שאל על מפרסמת את מבצע יום שלישי במהלך בוקר יום שלישי, מקרו קטן של `20` שניות דואג שהמבצע יתעדכן באתר מיד ולא יחכה ללילה:
- ‏**שם המקרו:** `El Al Tuesday Deal Morning`
- ‏**Trigger (טריגר):** `Date/Time` ← `Day/Time Trigger` ← סמן **`Tuesday`** בלבד, שעה **`11:00`** (אפשר להוסיף טריגר נוסף ב־`13:00` ליתר ביטחון).
- ‏**Actions (פעולות, לפי הסדר):**
  1. ‏`Applications` ← `Open Website` ← הדבק:
     ```text
     https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points#autosync=1
     ```
     ‏ובחר לפתוח באמצעות **`Firefox`**.
  2. ‏`MacroDroid Specific` ← `Wait Before Next Action` ← **`25` שניות**.
  3. ‏`Device Actions` ← `Home Screen`.

> [!WARNING]
> ‏אם ב־`11:00` ביום שלישי מישהו צופה בטלוויזיה בסלון, מקרו 2 יקפיץ את `Firefox` ל־`25` שניות ויחזור למסך הבית. אם זה מפריע, אפשר לוותר על מקרו 2 (מבצע יום שלישי ייסרק בכל מקרה במקרו הלילי) או לתזמן אותו לשעה שבה הטלוויזיה פנויה.

---

‏## שלב 5: בדיקה שוטפת ועדכוני סקריפט

- ‏**בדיקת תקינות:** היכנס אל `https://breezyflights.com` עם חשבון האדמין שלך — בסטטוס הסנכרון תראה את מועד הסנכרון האחרון מהלילה ואת מצב המחירון ומבצע יום שלישי.
- ‏**עדכון הסקריפט בעתיד:** ב־`Violentmonkey` על ה־`Shield`, לחץ על **`Check for updates`** כדי למשוך גרסאות חדשות מ־GitHub בלחיצה אחת.
