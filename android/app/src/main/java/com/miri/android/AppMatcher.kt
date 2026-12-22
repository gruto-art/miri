package com.miri.android

/**
 * Fuzzy matching of a spoken app name (Hebrew or English) to launcher labels.
 * Pure Kotlin, unit tested.
 */
object AppMatcher {

    data class App(val label: String, val packageName: String)

    /** Hebrew / colloquial names -> English words that appear in the real label or package. */
    private val aliases: Map<String, List<String>> = mapOf(
        "וואטסאפ" to listOf("whatsapp"), "ווטסאפ" to listOf("whatsapp"), "ואטסאפ" to listOf("whatsapp"),
        "וטסאפ" to listOf("whatsapp"), "וואצאפ" to listOf("whatsapp"), "ווצאפ" to listOf("whatsapp"),
        "כרום" to listOf("chrome"), "דפדפן" to listOf("chrome", "browser", "internet"),
        "מצלמה" to listOf("camera"), "הגדרות" to listOf("settings"), "יוטיוב" to listOf("youtube"),
        "מפות" to listOf("maps"), "גוגל מפות" to listOf("maps"), "ווייז" to listOf("waze"), "וויז" to listOf("waze"),
        "טלפון" to listOf("phone", "dialer"), "חייגן" to listOf("phone", "dialer"),
        "אנשי קשר" to listOf("contacts"), "הודעות" to listOf("messages", "messaging"),
        "גלריה" to listOf("gallery", "photos"), "תמונות" to listOf("photos", "gallery"),
        "שעון" to listOf("clock"), "מעורר" to listOf("clock"), "מחשבון" to listOf("calculator"),
        "יומן" to listOf("calendar"), "לוח שנה" to listOf("calendar"),
        "פייסבוק" to listOf("facebook"), "אינסטגרם" to listOf("instagram"), "טלגרם" to listOf("telegram"),
        "ספוטיפיי" to listOf("spotify"), "ג'ימייל" to listOf("gmail"), "גימייל" to listOf("gmail"),
        "מייל" to listOf("gmail", "email", "mail"), "גוגל" to listOf("google"),
        "חנות" to listOf("play store"), "פליי" to listOf("play store"), "חנות פליי" to listOf("play store"),
        "קבצים" to listOf("files", "my files"), "הקלטות" to listOf("recorder"), "מקליט" to listOf("recorder"),
        "פנס" to listOf("flashlight", "torch"), "מוזיקה" to listOf("music"), "טיקטוק" to listOf("tiktok"),
        "נטפליקס" to listOf("netflix"), "זום" to listOf("zoom"), "שיזוקו" to listOf("shizuku"),
        "טוויטר" to listOf("twitter", "x"), "לינקדאין" to listOf("linkedin"), "מסנג'ר" to listOf("messenger"),
        "גוגל דרייב" to listOf("drive"), "דרייב" to listOf("drive"), "מירי" to listOf("מירי"),
        "פתקים" to listOf("keep", "notes"), "קיפ" to listOf("keep"), "מזג אוויר" to listOf("weather"),
        "מגבית" to listOf("bit"), "ביט" to listOf("bit"), "פייבוקס" to listOf("paybox")
    )

    fun normalize(s: String): String =
        s.lowercase()
            .replace(Regex("[\\u0591-\\u05C7]"), "") // niqqud / cantillation
            .replace('׳', '\'').replace('’', '\'').replace('"', ' ').replace('״', ' ')
            .replace(Regex("^(את |אפליקציית |אפליקציה |האפליקציה |app )"), "")
            .replace(Regex("[^\\p{L}\\p{N}' ]"), " ")
            .replace(Regex("\\s+"), " ")
            .trim()

    /** Score 0..100 of how well [query] matches [app]. */
    fun score(query: String, app: App): Int {
        val q = normalize(query)
        if (q.isEmpty()) return 0
        val label = normalize(app.label)
        val pkg = app.packageName.lowercase()
        var best = scoreText(q, label)
        // Hebrew query that strips the ה- prefix ("הגלריה" -> "גלריה")
        if (q.startsWith("ה") && q.length > 2) best = maxOf(best, scoreText(q.substring(1), label) - 2)
        val targets = aliases[q] ?: aliases[q.removePrefix("ה")] ?: emptyList()
        for (t in targets) {
            best = maxOf(best, scoreText(t, label) - 1)
            if (pkg.contains(t.replace(" ", ""))) best = maxOf(best, 75)
        }
        if (q.length >= 4 && q.all { it in 'a'..'z' } && pkg.contains(q)) best = maxOf(best, 70)
        return best
    }

    private fun scoreText(q: String, label: String): Int {
        if (label.isEmpty()) return 0
        if (q == label) return 100
        if ((label.startsWith(q) && q.length >= 2) || (q.startsWith(label) && label.length >= 3)) return 85
        if (label.split(' ').any { it == q }) return 82
        if (label.contains(q) && q.length >= 3) return 70
        val sim = similarity(q, label)
        return (sim * 65).toInt()
    }

    /** 1 - normalized Levenshtein distance. */
    fun similarity(a: String, b: String): Double {
        if (a == b) return 1.0
        val m = a.length
        val n = b.length
        if (m == 0 || n == 0) return 0.0
        var prev = IntArray(n + 1) { it }
        var cur = IntArray(n + 1)
        for (i in 1..m) {
            cur[0] = i
            for (j in 1..n) {
                val cost = if (a[i - 1] == b[j - 1]) 0 else 1
                cur[j] = minOf(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            }
            val t = prev; prev = cur; cur = t
        }
        return 1.0 - prev[n].toDouble() / maxOf(m, n)
    }

    /** Best match with score >= [minScore], or null. */
    fun best(query: String, apps: List<App>, minScore: Int = 55): App? =
        apps.map { it to score(query, it) }
            .filter { it.second >= minScore }
            .maxByOrNull { it.second }
            ?.first

    /** Top [n] candidates, for error messages. */
    fun top(query: String, apps: List<App>, n: Int = 5): List<App> =
        apps.sortedByDescending { score(query, it) }.take(n)
}
