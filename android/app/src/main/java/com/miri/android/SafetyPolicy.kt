package com.miri.android

/**
 * Safety policy. Risk is decided HERE, by the app, from the real action that is about to run
 * (the real text of the node under the finger, the real shell command), never by the model.
 *
 * Pure Kotlin, no Android imports, so it runs in JVM unit tests.
 */
object SafetyPolicy {

    enum class Level { ALLOW, CONFIRM, BLOCK }

    data class Decision(val level: Level, val reason: String = "") {
        val allowed get() = level == Level.ALLOW
        val blocked get() = level == Level.BLOCK
    }

    private fun allow() = Decision(Level.ALLOW)
    private fun confirm(reason: String) = Decision(Level.CONFIRM, reason)
    private fun block(reason: String) = Decision(Level.BLOCK, reason)

    private fun worst(a: Decision, b: Decision): Decision = if (b.level.ordinal > a.level.ordinal) b else a

    // ---------------------------------------------------------------- taps

    /** English words matched as whole words (so "order" does not hit "border"). */
    private val riskyEnglish = Regex(
        "\\b(send|pay|payment|buy|order|place order|checkout|delete|remove|uninstall|install|call|" +
            "dial|publish|post|purchase|confirm purchase|transfer|subscribe|factory reset|erase)\\b",
        RegexOption.IGNORE_CASE
    )

    /** Hebrew stems matched as substrings (Hebrew glues prefixes: ושלח, לשלוח...). */
    private val riskyHebrew = listOf(
        "שלח", "שליחה", "לשלוח", "תשלום", "שלם", "לשלם", "קנה", "לקנות", "קנייה", "רכישה", "רכוש",
        "הזמן", "להזמין", "מחק", "מחיקה", "הסר", "הסרה", "התקן", "התקנה", "התקשר", "חייג", "חיוג",
        "שיחה קולית", "שיחת וידאו", "פרסם", "פרסום", "העבר כסף", "העברה", "אפס", "איפוס", "מנוי"
    )

    /**
     * Decide whether tapping (or long-pressing) a control is risky.
     * [label] is everything the user would read on that control: its text, its content
     * description, the text of its children and its view id.
     */
    fun classifyTap(label: String): Decision {
        val l = label.trim()
        if (l.isEmpty()) return allow()
        riskyEnglish.find(l)?.let { return confirm("לחיצה על \"${short(l)}\"") }
        val folded = foldFinals(l)
        for (w in riskyHebrew) if (folded.contains(foldFinals(w))) return confirm("לחיצה על \"${short(l)}\"")
        return allow()
    }

    /** Hebrew final letters -> regular forms, so the stem "הזמן" matches "הזמנה". */
    internal fun foldFinals(s: String): String =
        s.replace('ך', 'כ').replace('ם', 'מ').replace('ן', 'נ').replace('ף', 'פ').replace('ץ', 'צ')

    // ---------------------------------------------------------------- typing

    private val secretFieldHint = Regex(
        "(otp|one.?time|verification|verify|code|cvv|cvc|pin|passcode|password|card|credit|" +
            "קוד|סיסמ|אימות|כרטיס|אשראי|תוקף)",
        RegexOption.IGNORE_CASE
    )

    /**
     * Decide whether typing [text] into a field is allowed.
     * [isPassword] comes from AccessibilityNodeInfo.isPassword; [fieldInfo] is the field's
     * hint/id/description/current text.
     */
    fun classifyType(text: String, isPassword: Boolean, fieldInfo: String = ""): Decision {
        if (isPassword) return block("מירי לא מקלידה בשדות סיסמה")
        if (looksLikeCardNumber(text)) return block("מירי לא מקלידה מספרי כרטיס אשראי")
        val digits = text.trim()
        if (Regex("^\\d{3,8}$").matches(digits) && secretFieldHint.containsMatchIn(fieldInfo)) {
            return block("מירי לא מקלידה קודי אימות / CVV / PIN")
        }
        return allow()
    }

    /**
     * Pressing Enter after typing can submit (send a message, place an order). Allowed without asking only
     * for search / address fields.
     */
    fun classifyEnter(fieldInfo: String): Decision {
        if (Regex("(search|query|url|address|find|חיפוש|חפש|כתובת|location_bar|omnibox)", RegexOption.IGNORE_CASE)
                .containsMatchIn(fieldInfo)
        ) return allow()
        return confirm("Enter עלול לשלוח")
    }

    /** 13–19 digits (spaces/dashes allowed) that pass the Luhn check. */
    fun looksLikeCardNumber(text: String): Boolean {
        for (m in Regex("(?:\\d[ -]?){13,19}").findAll(text)) {
            val d = m.value.filter { it.isDigit() }
            if (d.length in 13..19 && luhn(d)) return true
        }
        return false
    }

    private fun luhn(d: String): Boolean {
        var sum = 0
        var alt = false
        for (i in d.length - 1 downTo 0) {
            var n = d[i] - '0'
            if (alt) {
                n *= 2
                if (n > 9) n -= 9
            }
            sum += n
            alt = !alt
        }
        return sum % 10 == 0
    }

    // ---------------------------------------------------------------- shell

    private val readOnlyCommands = setOf(
        "ls", "cat", "getprop", "dumpsys", "echo", "pwd", "whoami", "id", "date", "uptime", "df", "du",
        "ps", "wc", "head", "tail", "grep", "find", "stat", "which", "uname", "ip", "ifconfig", "ping",
        "free", "top", "printenv", "env", "sleep", "true", "false", "basename", "dirname", "sort", "uniq",
        "cut", "tr", "file", "cd", "md5sum", "sha256sum", "logcat", "service", "lsof", "netstat", "pidof", "test"
    )

    private val secretPath = Regex(
        "(/data/data|/data/user|/data/system|/data/misc|shared_prefs|accounts\\.db|\\.ssh|keystore|" +
            "token|credential|secret|password|\\.key\\b|wallet)",
        RegexOption.IGNORE_CASE
    )

    private val storageRoots = Regex(
        "^(/|/\\*|/sdcard/?|/sdcard/\\*|/storage/?|/storage/\\*|/storage/emulated(/0)?/?|/storage/emulated(/0)?/\\*|" +
            "/data/?|/data/\\*|/system/?|/system/\\*|/vendor/?|~/?|\\*|\\.|\\.\\./?|\\\$HOME/?|/mnt/?|/mnt/sdcard/?)$"
    )

    /** Classify a full shell command line (pipes, ;, &&, || are split and the worst part wins). */
    fun classifyShell(command: String): Decision {
        val cmd = command.trim()
        if (cmd.isEmpty()) return block("פקודה ריקה")

        // Whole-line checks first (they cannot be hidden by splitting).
        val lower = cmd.lowercase()
        if (Regex("(^|[\\s;&|(`$])su(\\s|$|;|&|\\|)").containsMatchIn(lower) || lower.startsWith("su ")) {
            return block("su (root) חסום")
        }
        if (Regex("(^|[^a-z])(wipe|factory.?reset|master_?clear)").containsMatchIn(lower)) {
            return block("איפוס/מחיקת מכשיר חסומים")
        }
        if (Regex("reboot\\s+(-p\\s+)?(recovery|bootloader|fastboot|download|edl)").containsMatchIn(lower)) {
            return block("אתחול ל-recovery/bootloader חסום")
        }
        if (Regex("\\b(mkfs|fastboot|flash_image)\\b").containsMatchIn(lower) ||
            Regex("\\bdd\\b.*\\bof=/dev/").containsMatchIn(lower)
        ) {
            return block("כתיבה ישירה לאחסון חסומה")
        }
        if (looksLikeCardNumber(cmd)) return block("מספר כרטיס אשראי בפקודה")

        var result = allow()
        if (cmd.contains("$(") || cmd.contains("`")) {
            result = worst(result, confirm("פקודה מורכבת (החלפת פקודה)"))
        }
        for (m in redirect.findAll(cmd)) {
            val target = m.groupValues[1]
            if (!target.startsWith("&") && target != "/dev/null") {
                result = worst(result, confirm("כתיבה לקובץ"))
            }
        }
        if (Regex("\\|\\s*(sh|bash|tee)\\b").containsMatchIn(cmd)) {
            result = worst(result, confirm("הרצת סקריפט / כתיבה"))
        }
        for (part in splitCommands(cmd.replace(redirect, " "))) {
            result = worst(result, classifySingle(part))
            if (result.blocked) return result
        }
        return result
    }

    private val redirect = Regex("\\d*>{1,2}\\s*(&?[^\\s;&|]*)")

    internal fun splitCommands(cmd: String): List<String> =
        cmd.split(Regex("\\|\\||&&|;|\\||\\n|&"))
            .map { it.trim() }
            .filter { it.isNotEmpty() }

    private fun tokens(part: String): List<String> =
        part.split(Regex("\\s+")).map { it.trim('"', '\'') }.filter { it.isNotEmpty() }

    private fun classifySingle(part: String): Decision {
        var t = tokens(part)
        // strip leading env assignments and harmless wrappers
        while (t.isNotEmpty() && (Regex("^[A-Za-z_][A-Za-z0-9_]*=.*").matches(t[0]) || t[0] in setOf("busybox", "toybox", "nohup", "timeout", "time"))) {
            t = t.drop(1)
            if (t.isNotEmpty() && t[0].all { it.isDigit() }) t = t.drop(1) // timeout N
        }
        if (t.isEmpty()) return allow()
        val c = t[0].substringAfterLast('/')
        val args = t.drop(1)
        val a1 = args.getOrNull(0) ?: ""
        val a2 = args.getOrNull(1) ?: ""

        return when (c) {
            "su", "sudo" -> block("su (root) חסום")
            "rm", "rmdir" -> {
                val recursive = args.any { it.startsWith("-") && (it.contains('r') || it.contains('R')) } ||
                    args.contains("--recursive")
                val targets = args.filter { !it.startsWith("-") }
                if (recursive && targets.any { storageRoots.matches(it) }) block("מחיקה של תיקיית שורש חסומה")
                else if (targets.any { storageRoots.matches(it) }) block("מחיקה של תיקיית שורש חסומה")
                else confirm("מחיקת קבצים")
            }
            "mv", "cp", "chmod", "chown", "ln", "mkdir", "touch", "tee", "truncate", "setprop", "kill",
            "killall", "pkill", "svc", "monkey", "content", "sh", "bash", "mount", "umount", "dd", "sed",
            "appops", "device_config", "locksettings", "bmgr", "sm" -> {
                if (c == "sed" && !args.any { it == "-i" || it.startsWith("-i") }) allow()
                else if (c == "locksettings") block("שינוי נעילת מסך חסום")
                else confirm("פקודה שמשנה את המכשיר ($c)")
            }
            "reboot", "shutdown", "halt", "poweroff" -> confirm("כיבוי/אתחול המכשיר")
            "cat" -> if (args.any { secretPath.containsMatchIn(it) }) confirm("קריאת קובץ רגיש") else allow()
            "settings" -> if (a1 == "get" || a1 == "list") allow() else confirm("שינוי הגדרות מערכת")
            "pm" -> when (a1) {
                "list", "path", "dump", "resolve-activity", "query-activities", "has-feature" -> allow()
                else -> confirm("ניהול אפליקציות (pm $a1)")
            }
            "cmd" -> when {
                a1 == "package" && a2 in setOf("list", "resolve-activity", "query-activities", "dump", "path") -> allow()
                a1 in setOf("battery", "wifi", "connectivity", "netpolicy", "power", "display", "activity", "statusbar", "notification", "role", "media_session", "audio", "uimode", "overlay", "jobscheduler", "deviceidle", "location", "bluetooth_manager", "phone") &&
                    a2 in setOf("get", "list", "status", "dump", "help", "get-state", "get-mode") -> allow()
                else -> confirm("פקודת מערכת (cmd $a1)")
            }
            "am" -> when (a1) {
                "stack", "task", "get-config", "get-current-user", "monitor" -> if (a2 == "remove") confirm("סגירת משימה") else allow()
                "start", "start-activity" -> {
                    val p = part.lowercase()
                    if (p.contains("action.call") || p.contains("tel:") || p.contains("action.send") ||
                        p.contains("smsto:") || p.contains("sms:") || p.contains("mailto:") || p.contains("delete")
                    ) confirm("פתיחת שיחה/שליחה")
                    else allow()
                }
                else -> confirm("פקודת am $a1")
            }
            "wm" -> if (args.isEmpty() || (args.size == 1 && a1 in setOf("size", "density"))) allow() else confirm("שינוי תצוגה (wm)")
            "input" -> {
                if (a1 == "keyevent" && args.drop(1).all { it.uppercase().removePrefix("KEYCODE_") in benignKeys }) allow()
                else confirm("הקשה/הקלדה על המסך דרך shell")
            }
            "screencap", "uiautomator" -> allow()
            "logcat" -> if (args.any { it == "-c" || it == "--clear" }) confirm("ניקוי לוג") else allow()
            "find" -> if (args.any { it == "-delete" || it == "-exec" || it == "-execdir" }) confirm("find עם מחיקה/הרצה") else allow()
            in readOnlyCommands -> allow()
            else -> confirm("פקודה לא מוכרת ($c)")
        }
    }

    private val benignKeys = setOf(
        "BACK", "HOME", "APP_SWITCH", "VOLUME_UP", "VOLUME_DOWN", "VOLUME_MUTE", "DPAD_UP", "DPAD_DOWN",
        "DPAD_LEFT", "DPAD_RIGHT", "MEDIA_PLAY_PAUSE", "MEDIA_NEXT", "MEDIA_PREVIOUS", "MEDIA_PLAY", "MEDIA_PAUSE",
        "WAKEUP", "MENU", "TAB", "MOVE_HOME", "MOVE_END", "PAGE_UP", "PAGE_DOWN", "4", "3", "187", "24", "25", "224"
    )

    private fun short(s: String) = if (s.length > 40) s.take(40) + "…" else s
}
