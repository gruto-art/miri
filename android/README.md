# מירי לאנדרואיד (Miri for Android)

מירי היא עוזרת קולית בעברית שרצה **כולה בתוך הטלפון** ומפעילה אותו מבפנים: קוראת את המסך של כל אפליקציה, מקישה, מקלידה, גוללת, פותחת אפליקציות ומריצה פקודות טרמינל. זה לא שלט רחוק ממחשב.

## התקנה

1. הורד את `Miri-android-0.1.0.apk` מעמוד ה-Releases של המאגר (תג `android-v0.1.0`).
2. פתח את הקובץ בטלפון. אם אנדרואיד חוסם: אשר "התקנה ממקורות לא ידועים" לדפדפן או למנהל הקבצים שממנו פתחת.
   (Play Store לא מארח אפליקציות מהסוג הזה, אז מתקינים ישירות.)
3. פתח את מירי. במסך הראשי יש רשימת בדיקה, וליד כל שורה כפתור שמוביל למסך הנכון:
   - **שירות נגישות**: הגדרות ← נגישות ← אפליקציות מותקנות ← מירי ← הפעל.
     באנדרואיד 13 ומעלה האפשרות עלולה להיות אפורה ("הגדרה מוגבלת"). אז: הגדרות ← אפליקציות ← מירי ← תפריט ⋮ למעלה ← **"אפשר הגדרות מוגבלות"**, וחזור להפעיל.
   - **מיקרופון**: אשר את ההרשאה.
   - **מפתח Claude API**: צור מפתח ב-Claude Console (console.anthropic.com ← API Keys) והדבק אותו. החיוב הוא לפי שימוש, בחשבון שלך. המפתח נשמר מוצפן בטלפון (EncryptedSharedPreferences) ולא נכתב ליומן.
4. מופיע כפתור סגול צף עם האות מ מעל כל האפליקציות:
   **הקשה** = מירי מקשיבה. **לחיצה ארוכה** = עצירת המשימה. **גרירה** = הזזת הכפתור.
   אפשר גם לכתוב בקשה במסך הראשי וללחוץ "שלחי".

### Shizuku: כוחות טרמינל (רשות)

בלי Shizuku, הכלי `shell` רץ בתוך ארגז החול של האפליקציה ויכול לעשות מעט מאוד. עם Shizuku מירי מריצה פקודות בהרשאות של `adb shell`, למשל `input`, `am`, `pm`, `settings`, `dumpsys`, `cmd` ו-`getprop`.

1. התקן את Shizuku (מ-Play Store או מ-GitHub).
2. הפעל אותו לפי המדריך (https://shizuku.rikka.app/guide/setup/). באנדרואיד 11 ומעלה אפשר דרך "ניפוי באגים אלחוטי", בלי מחשב. אחרי כל הפעלה מחדש של הטלפון צריך להפעיל אותו שוב.
3. במירי לחץ "אשר" בשורת Shizuku.

במסך "טרמינל" אפשר להקליד פקודות בעצמך.

## מה מירי יודעת לעשות

- לקרוא את המסך של האפליקציה שמולך: רשימה ממוספרת של כפתורים, טקסטים ושדות. תוכן של שדות סיסמה לא נקרא אף פעם.
- להקיש, ללחוץ לחיצה ארוכה, להקליד, לגלול ולהחליק. לחזור אחורה, למסך הבית, לאפליקציות אחרונות, להתראות, להגדרות מהירות ולנעילת מסך.
- לפתוח אפליקציה לפי השם, בעברית או באנגלית ("וואטסאפ", "הגדרות", "Chrome").
- לצלם מסך כשהרשימה לא מספיקה, למשל במשחק, במפה או בתמונה.
- להריץ פקודות טרמינל (עדיף עם Shizuku).
- לענות בקול בעברית. אפשר לכבות את זה בהגדרות.

## בטיחות

ההחלטה מה מסוכן מתקבלת **באפליקציה**, לפי הפעולה האמיתית, ולא על ידי המודל:
- **אישור שלך** (כרטיס כן/לא, וגם אפשר להגיד "כן" או "לא") נדרש לפני לחיצה על שליחה, תשלום, קנייה, הזמנה, מחיקה, הסרה, התקנה, שיחה או פרסום. גם לפני Enter שעלול לשלוח, ולפני פקודות טרמינל שמשנות משהו (`pm uninstall/disable/clear`, `settings put`, `am force-stop`, `rm`, `mv`, `reboot`, `svc`, `wm`, `input tap`...).
- **חסום לגמרי**: `su`, מחיקה של תיקיות שורש באחסון, איפוס יצרן או wipe, אתחול ל-recovery או bootloader, הקלדה בשדות סיסמה, ומספרי כרטיס אשראי, קודי אימות (OTP), CVV ו-PIN.
- פקודות קריאה בלבד (`ls`, `cat` של קבצים לא רגישים, `getprop`, `dumpsys`, `pm list`) רצות בלי לשאול.

## מגבלות

- אפליקציות בנקים ותשלומים חוסמות לפעמים נגישות או צילומי מסך (FLAG_SECURE). שם מירי לא תוכל לפעול, וזה מכוון.
- אפליקציות שמצוירות כולן כתמונה (משחקים, חלק מ-WebView) נשענות על צילום מסך ועל הקשה לפי קואורדינטות, ושם הדיוק נמוך יותר.
- זיהוי הדיבור הוא של המכשיר (Google). אם אין חבילת עברית אופליין, הזיהוי צריך אינטרנט.
- כל בקשה נשלחת ל-Claude API עם תוכן המסך הנוכחי. אל תשתמש במירי על מסכים שאתה לא רוצה לשלוח.
- עד 25 צעדים לבקשה.

---

# Miri for Android (English)

A Hebrew voice assistant that runs **entirely on the phone** and operates it from the inside, through an Accessibility Service. It reads the active app's UI tree, taps, types, scrolls, swipes, opens apps by name and runs shell commands. It is not a remote control.

**Install:** download `Miri-android-0.1.0.apk` from the `android-v0.1.0` release and allow installing from unknown sources. The Play Store won't host this kind of app, so it is installed directly. Then, in the app:
1. Enable the Accessibility service. On Android 13+ you may first need App info → ⋮ → "Allow restricted settings".
2. Grant microphone access.
3. Paste a Claude API key from the Claude Console. Billing is per use, on your account. The key is stored with EncryptedSharedPreferences and never logged.

A floating purple "מ" button appears over all apps. Tap it to talk, long-press to stop, drag to move it.

**Shizuku (optional):** with Shizuku running and permission granted, the `shell` tool runs as the adb shell user (`input`, `am`, `pm`, `settings`, `dumpsys`, `cmd`...). Without it, commands run inside the app sandbox, which can do very little. There is also an in-app Terminal screen.

**Brain:** Claude Messages API through the official Anthropic Java SDK (`com.anthropic:anthropic-java`), called from Kotlin. Models: `claude-opus-5-5` (default, effort `low` for speed), `claude-sonnet-5-5` or `claude-haiku-5-5`. It is a manual tool-use loop, so the app can stop for your confirmation. The full assistant content, including thinking blocks, is passed back unchanged each turn.

**Safety:** the app classifies every real action (`SafetyPolicy.kt`, unit tested), never the model.
- Asks first: send, pay, buy, order, delete, uninstall, install, call or publish buttons; Enter that may submit; state-changing shell commands.
- Blocks: `su`, wiping storage roots, factory reset, reboot to recovery or bootloader, typing into password fields, card numbers and OTP/CVV/PIN codes.

**Limits:** banking apps may block accessibility or screenshots. Canvas-only apps fall back to screenshots and coordinates. Every request sends the current screen content to the Claude API.

**Build:** GitHub Actions only (`.github/workflows/android.yml`): `gradle testDebugUnitTest assembleDebug` with AGP 8.7, Kotlin 2.0 and Gradle 8.11. Plain Android Views, minSdk 30, targetSdk 35.
