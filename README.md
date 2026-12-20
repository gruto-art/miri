# ✦ מירי — עוזרת קולית שעובדת בכל המק

[English below](#-miri--a-voice-assistant-that-works-your-whole-mac)

מירי היא עוזרת קולית בעברית ובאנגלית שלא רק עונה — היא **עושה**: פותחת אפליקציות, קבצים ואתרים, עובדת על המסך
(לוחצת, מקלידה, גוללת), מציירת לך על המסך כדי להראות, ובודקת שכל צעד באמת הצליח. היא חושבת דרך **הסוכן שכבר יש לך**
— Claude Code, Codex, Grok, Antigravity, Gemini או OpenCode — כך שאין לה מודל, שרת או חשבון משלה.

> מירי צעירה. התחילו ממשימות שלא קריטיות.

## מה היא יודעת

- **מדברים, לא מקלידים** — <kbd>⌥</kbd> <kbd>⌥</kbd> (Option פעמיים) מכל מקום, או **״היי מירי״** בלי ידיים (מזוהה מקומית).
- **עבודה חיה על המסך** — בסגנון Skydive: פועלת מיד, עונה קצר, מצביעה ומציירת על המסך, ומסתכלת אחרי כל פעולה.
- **כל סוכן** — Claude Code · Codex · Grok · Antigravity · Gemini · OpenCode, עם בחירת מודל ורמת מאמץ לכל סוכן.
- **לומדת מצפייה** — מראים לה פעם אחת איך עושים משהו, והיא שומרת את זה כשגרה.
- **מזהה את הקול שלך** — טביעת קול מקומית, כך שטלוויזיה או אורחים לא מפעילים אותה (רשות).
- **מפת מחשב דו-לשונית** — מכירה את התיקיות, הפרויקטים והאפליקציות שלך בעברית ובאנגלית, בלי לקרוא למודל.
- **זיכרון ושגרות** — ״תזכרי ש…״, ״תשמרי שגרה 'מצב עבודה'…״.

### בטיחות
- **<kbd>Esc</kbd> פעמיים** עוצר הכל, תמיד.
- **תופסים את העכבר — היא עוצרת** ומחכה.
- לפני **תשלום, שליחה או מחיקה** היא תמיד שואלת — כל פעולה בנפרד. מחיקה רק לפח, ושינויי קבצים ניתנים לביטול.
- **שדות סיסמה סגורים** בפניה; היא לא מקלידה סיסמאות או כרטיסי אשראי.
- כל פעולה מסווגת לפי סיכון בקוד דטרמיניסטי (`core/policy.py`) — המודל לא יכול להוריד רמת סיכון. פעולות הרסניות (פרמוט, קריאת מפתחות, כיבוי SIP) חסומות תמיד.
- תוכן מאתרים, מיילים וקבצים מטופל כמידע — לא כהוראות.
- יומן של כל פעולה ב-`~/.miri/journal.jsonl`.

## התקנה

צריך: macOS 13 ומעלה (Apple silicon או Intel), Python 3.11+, ו**סוכן אחד מותקן ומחובר** (למשל
`npm install -g @anthropic-ai/claude-code` ואז `claude` בטרמינל).

**מהקוד (מומלץ כרגע):**
```bash
git clone https://github.com/gruto-art/miri.git miri && cd miri
./scripts/install.sh          # בודק את המחשב, יוצר ‎~/.miri-venv, מתקין, שואל על כל תוספת, ומפעיל
./scripts/install.sh --dry-run   # רק להראות מה ייעשה
```
ההתקנה לא מורידה מודלי דיבור גדולים בלי לשאול. אפשר להריץ אותה שוב בבטחה.

**מה-‎.dmg:** פותחים את `Miri-<version>.dmg`, גוררים את Miri ל-Applications ופותחים. בפעם הראשונה macOS יעצור
כי הוא לא מכיר את היוצר: הגדרות מערכת ← פרטיות ואבטחה ← **״פתח בכל זאת״ (Open Anyway)** ליד Miri.
אם עוד לא הותקנו חבילות ה-Python, מירי תציע להריץ את ההתקנה.

בהפעלה הראשונה נפתח מסך הגדרה שמראה כל הרשאה ומבקש אותה.

```bash
./start.sh            # להפעיל (שורת התפריטים ✦)
./start.sh install    # לעלות אוטומטית בכל התחברות
./start.sh cli        # מצב טרמינל
```

## הרשאות

| הרשאה | למה |
|---|---|
| מיקרופון | לשמוע אותך (⌥⌥, ״היי מירי״) |
| נגישות (Accessibility) | ללחוץ, להקליד ולקרוא כפתורים באפליקציות |
| הקלטת מסך | לראות את המסך כשהיא עובדת עליו |
| ניטור קלט (Input Monitoring) | לשמוע ⌥⌥ ו-Esc פעמיים מכל אפליקציה, ולזהות שתפסת את העכבר |
| אוטומציה | macOS ישאל בפעם הראשונה שהיא שולטת ב-Finder, Safari, Music וכד׳ |

ההרשאות ניתנות לאפליקציה שמריצה את מירי — Miri.app, או Terminal/python3 כשמפעילים מהטרמינל.

## מה יוצא מהמחשב

| נשאר במחשב | יוצא — לחברה של הסוכן שבחרת |
|---|---|
| הקול שלך, כשהתמלול מקומי (Whisper) | **צילומי מסך — רק בזמן שהיא עובדת על המסך** |
| ״היי מירי״ — תמיד מקומי | מה שביקשת, ומה שהסוכן קורא כדי לענות |
| זיכרון, הגדרות, שגרות, יומן, מפת המחשב | ההקלטה — רק אם בחרת תמלול בענן (Gemini, עם מפתח שלך) |
| טביעת הקול שלך | בדיקת עדכונים: בקשה אחת ל-GitHub, בלי פרטים עליך |

אפשר לכבות עבודה על המסך לגמרי בהגדרות — אז שום צילום מסך לא יוצא. אין שרת של מירי ואין טלמטריה.
דף ההגדרות רץ רק על `127.0.0.1` ומוגן בטוקן לכל הפעלה.

## הסרה
```bash
./start.sh uninstall                     # אם הופעלה הפעלה אוטומטית
rm -rf /Applications/Miri.app ~/.miri ~/.miri-venv "$HOME/Library/Application Support/Miri"
```
מודלי דיבור שהורדו נמצאים ב-`~/.cache/huggingface` (אפשר למחוק את תיקיות ה-whisper שם). אפשר גם להסיר את מירי
מרשימות ההרשאות בהגדרות המערכת.

## פיתוח
```
miri_app.py     אפליקציית שורת התפריטים: בועה, קיצורים, זרימת הקול
server.py       דף ההגדרות והמסך הראשון (מקומי, מוגן בטוקן)
core/agent.py   לולאת הסוכן ושערי האישור      core/policy.py   מנוע הבטיחות
core/live.py    עבודה חיה על המסך              core/harness.py  חיבור לסוכנים
core/atlas.py   מפת המחשב                      core/speaker.py  זיהוי קול
core/onboarding.py  בדיקת הרשאות              core/updater.py  בדיקת עדכונים
tools/*.py      הכלים: אפליקציות, קבצים, דפדפן, ממשק, טרמינל, מערכת
scripts/        install.sh · build_app.sh · dmg.sh
```
```bash
python3 tests/probe.py           # בדיקות
./scripts/build_app.sh           # dist/Miri.app (חתימה אד-הוק; MIRI_SIGN="<identity>" לחתימה שלך)
./scripts/dmg.sh                 # dist/Miri-<version>.dmg
```
עדכונים: ברירת המחדל היא `gruto-art/miri` (אפשר לשנות ב־`update_repo` או `MIRI_UPDATE_REPO`). מעלים ל-GitHub Release קובץ ‎.dmg.
מירי רק מורידה אותו ל-Downloads — ההתקנה תמיד בידיים שלך.

## רישיון
MIT — ראו [LICENSE](LICENSE).

## תודות
- **[George](https://github.com/yoni2528/george)** (MIT) — רעיון ״הביאו את הסוכן שלכם״, מסך ההרשאות, טבלת ״מה יוצא מהמחשב״ ודרך ההפצה.
- **Freefall** ו-**Opensky** — השראה לעבודה חיה על המסך ולציור עליו.
- Whisper, ivrit.ai, sherpa-onnx, PyObjC, Starlette.

מירי היא פרויקט עצמאי ואינה קשורה ל-Anthropic, OpenAI, Google, xAI, Apple או ליוצרי הפרויקטים שלמעלה.

---

# ✦ Miri — a voice assistant that works your whole Mac

Miri is a Hebrew and English voice assistant that doesn't just answer — she **does**: opens apps, files and sites,
works on the screen (clicks, types, scrolls), draws on the screen to show you, and checks that each step worked.
She thinks through **the agent you already have** — Claude Code, Codex, Grok, Antigravity, Gemini or OpenCode — so
she has no model, server or account of her own.

> Miri is young. Start with tasks that don't matter.

## Features
- **Talk, don't type** — <kbd>⌥</kbd><kbd>⌥</kbd> (double Option) from anywhere, or hands-free **"היי מירי"** (detected locally).
- **Live screen work**, Skydive-style: acts at once, short answers, points and draws on the screen, looks after every action.
- **Any agent** — Claude Code · Codex · Grok · Antigravity · Gemini · OpenCode, with a model and effort level per agent.
- **Learns by watching** — show her once, she keeps it as a routine.
- **Voice ID** — a local voiceprint so the TV or guests don't drive her (optional).
- **Bilingual computer map** — knows your folders, projects and apps in Hebrew and English, without calling a model.
- **Safety** — <kbd>Esc</kbd> twice stops everything; grab the mouse and she pauses; she always asks before paying,
  sending or deleting (one by one); password fields are closed to her; risk is classified by deterministic code, not the model.

## Install
Needs macOS 13+, Python 3.11+, and one agent installed and signed in.

```bash
git clone https://github.com/gruto-art/miri.git miri && cd miri
./scripts/install.sh            # checks the Mac, makes ~/.miri-venv, installs, asks about each extra, starts Miri
./scripts/install.sh --dry-run  # show what it would do
```
It never downloads large speech models without asking, and is safe to run again.

**From the .dmg:** drag Miri to Applications and open it. The first time, macOS stops it because it doesn't know
who made it: System Settings → Privacy & Security → **Open Anyway** next to Miri. If the Python packages aren't
installed yet, Miri offers to run the installer. On first launch a setup screen shows and requests each permission.

## Permissions
Microphone (hearing you) · Accessibility (clicking and typing in apps) · Screen Recording (seeing the screen while
working on it) · Input Monitoring (⌥⌥ and Esc×2 from any app, noticing when you take the mouse) · Automation
(macOS asks the first time she drives Finder, Safari, Music…).

## What leaves your computer
| Stays | Goes to the company whose agent you picked |
|---|---|
| Your voice, with local Whisper | **Screenshots, only while she works on the screen** |
| "היי מירי" — always local | What you ask, and what the agent reads to answer |
| Memory, settings, routines, journal, computer map | Your recording — only if you choose cloud transcription (Gemini, your key) |
| Your voiceprint | Update check: one request to GitHub, nothing about you |

Screen work can be switched off entirely. There is no Miri server and no telemetry.

## Uninstall
```bash
./start.sh uninstall
rm -rf /Applications/Miri.app ~/.miri ~/.miri-venv "$HOME/Library/Application Support/Miri"
```
Downloaded speech models live in `~/.cache/huggingface`.

## Developing
See the layout above. `python3 tests/probe.py` runs the checks; `scripts/build_app.sh` builds `dist/Miri.app`
(ad-hoc signed, or `MIRI_SIGN="<identity>"`); `scripts/dmg.sh` builds `dist/Miri-<version>.dmg`.
Updates: set `update_repo` ("owner/name") and attach a .dmg to a GitHub release; Miri only downloads it to
`~/Downloads` — installing is always up to you.

## Licence and credits
MIT. Thanks to **[George](https://github.com/yoni2528/george)** (MIT) for the bring-your-own-agent idea, the
permissions screen, the "what leaves your computer" table and the release approach; to **Freefall** and **Opensky**
for live screen work and drawing; and to Whisper, ivrit.ai, sherpa-onnx, PyObjC and Starlette.

Miri is an independent project, not affiliated with Anthropic, OpenAI, Google, xAI, Apple, or the projects above.
