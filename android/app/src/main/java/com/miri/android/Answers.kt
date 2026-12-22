package com.miri.android

/** Pure helpers for understanding short spoken answers (unit tested). */
object Answers {
    private fun words(t: String) = t.lowercase().split(Regex("[^\\p{L}\\p{N}']+")).filter { it.isNotEmpty() }
    private val yesWords = setOf("כן", "בטח", "אשרי", "אשר", "מאשר", "תאשרי", "אישור", "יאללה", "סבבה", "yes", "ok", "okay", "אוקיי", "נכון")
    private val noWords = setOf("לא", "בטל", "בטלי", "עצרי", "עצור", "אל", "no", "cancel", "stop", "תעצרי")
    private val stopWords = setOf("עצרי", "עצור", "תעצרי", "די", "stop", "בטלי", "בטל", "תפסיקי")

    fun isNo(t: String): Boolean = words(t).any { it in noWords }
    fun isYes(t: String): Boolean = !isNo(t) && words(t).any { it in yesWords }
    fun isStop(t: String): Boolean = words(t).let { w -> w.isNotEmpty() && w.size <= 3 && w.any { it in stopWords } }
}
