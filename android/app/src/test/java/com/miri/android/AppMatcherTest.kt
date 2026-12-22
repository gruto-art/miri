package com.miri.android

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class AppMatcherTest {
    private val apps = listOf(
        AppMatcher.App("WhatsApp", "com.whatsapp"),
        AppMatcher.App("Chrome", "com.android.chrome"),
        AppMatcher.App("הגדרות", "com.android.settings"),
        AppMatcher.App("Camera", "com.sec.android.app.camera"),
        AppMatcher.App("YouTube", "com.google.android.youtube"),
        AppMatcher.App("Maps", "com.google.android.apps.maps"),
        AppMatcher.App("Waze", "com.waze"),
        AppMatcher.App("Gmail", "com.google.android.gm"),
        AppMatcher.App("Play Store", "com.android.vending"),
        AppMatcher.App("Calculator", "com.sec.android.app.popupcalculator")
    )

    private fun pkg(q: String) = AppMatcher.best(q, apps)?.packageName

    @Test fun exactEnglish() = assertEquals("com.whatsapp", pkg("WhatsApp"))
    @Test fun lowercaseEnglish() = assertEquals("com.android.chrome", pkg("chrome"))
    @Test fun hebrewWhatsapp() = assertEquals("com.whatsapp", pkg("וואטסאפ"))
    @Test fun hebrewWhatsappVariant() = assertEquals("com.whatsapp", pkg("ווטסאפ"))
    @Test fun hebrewLabelExact() = assertEquals("com.android.settings", pkg("הגדרות"))
    @Test fun hebrewWithPrefixWord() = assertEquals("com.android.settings", pkg("את ההגדרות"))
    @Test fun hebrewCamera() = assertEquals("com.sec.android.app.camera", pkg("מצלמה"))
    @Test fun hebrewYoutube() = assertEquals("com.google.android.youtube", pkg("יוטיוב"))
    @Test fun hebrewWaze() = assertEquals("com.waze", pkg("ווייז"))
    @Test fun hebrewGmail() = assertEquals("com.google.android.gm", pkg("ג'ימייל"))
    @Test fun hebrewCalculator() = assertEquals("com.sec.android.app.popupcalculator", pkg("מחשבון"))
    @Test fun typo() = assertEquals("com.whatsapp", pkg("whatsap"))
    @Test fun playStore() = assertEquals("com.android.vending", pkg("play store"))
    @Test fun nothingForNonsense() = assertNull(pkg("קקקקקקקקקקקק"))
    @Test fun normalizeStripsNiqqud() = assertEquals("מירי", AppMatcher.normalize("מִירִי"))
    @Test fun similarityBounds() {
        assertEquals(1.0, AppMatcher.similarity("abc", "abc"), 0.0001)
        assertTrue(AppMatcher.similarity("abc", "xyz") < 0.01)
    }
}
